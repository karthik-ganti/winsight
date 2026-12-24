// WinSight server API: the same endpoints the web dashboard uses.
import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart' show kDebugMode;
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:http/http.dart' as http;

/// Server address baked in at build time (`--dart-define=WINSIGHT_SERVER=https://...`),
/// so the address stays out of the source code. The user can change it on the login screen.
const defaultServer = String.fromEnvironment('WINSIGHT_SERVER');

class ApiError implements Exception {
  ApiError(this.message, [this.status, this.code, this.detail]);
  final String message;
  final int? status;
  final String? code; // set when the server answers {"detail": {"code": ..., "message": ...}}
  final Map<String, dynamic>? detail;
  @override
  String toString() => message;
}

class Api {
  Api._();
  static final Api instance = Api._();

  // Android Keystore-backed storage for the session token.
  static const _store = FlutterSecureStorage();
  http.Client _client = http.Client();

  /// Tests: talk to a fake server, signed in (or out, with token null), without touching secure storage.
  void useForTests(http.Client client, {String server = 'https://test.invalid', String? token = 'test'}) {
    _client = client;
    this.server = server;
    _token = token;
  }

  String server = defaultServer;
  String? _token;

  /// Called when the server rejects the session (expired or revoked): back to login.
  void Function()? onLoggedOut;

  bool get signedIn => _token != null;

  Future<void> load() async {
    server = await _store.read(key: 'server') ?? defaultServer;
    _token = await _store.read(key: 'token');
  }

  static String normalise(String url) {
    var s = url.trim();
    while (s.endsWith('/')) {
      s = s.substring(0, s.length - 1);
    }
    if (s.isNotEmpty && !s.contains('://')) s = 'https://$s';
    return s;
  }

  Future<void> login(String serverUrl, String email, String password, {bool register = false, String name = ''}) async {
    _useServer(serverUrl);
    final body = {'email': email.trim(), 'password': password, 'remember': true, if (register) 'name': name.trim()};
    await _keep(await _send('POST', register ? '/api/auth/register' : '/api/auth/login', body: body, auth: false));
  }

  /// Sign in with an ID token from Google. The server checks the token itself. When an account
  /// with that email already has a password, the first time fails with code "password_required"
  /// and is repeated with [password] to connect Google to that account.
  Future<void> loginWithGoogle(String serverUrl, String idToken, {String? password}) async {
    _useServer(serverUrl);
    final body = {'id_token': idToken, 'remember': true, if (password != null) 'password': password};
    await _keep(await _send('POST', '/api/auth/google', body: body, auth: false));
  }

  void _useServer(String serverUrl) {
    final base = normalise(serverUrl);
    final uri = Uri.tryParse(base);
    // Release builds talk only HTTPS; debug builds may use a local test server.
    final localDev = kDebugMode && uri?.scheme == 'http' && uri?.host == 'localhost';
    if (uri == null || (uri.scheme != 'https' && !localDev) || uri.host.isEmpty) {
      throw ApiError('The server address must start with https://');
    }
    server = base;
  }

  Future<void> _keep(dynamic r) async {
    _token = r['access_token'] as String;
    await _store.write(key: 'server', value: server);
    await _store.write(key: 'token', value: _token);
  }

  Future<void> logout() async {
    _token = null;
    await _store.delete(key: 'token');
  }

  Future<dynamic> get(String path) => _send('GET', path);
  Future<dynamic> post(String path, [Map<String, dynamic>? body]) => _send('POST', path, body: body);
  Future<dynamic> put(String path, Map<String, dynamic> body) => _send('PUT', path, body: body);
  Future<dynamic> delete(String path) => _send('DELETE', path);

  Future<dynamic> _send(String method, String path, {Map<String, dynamic>? body, bool auth = true}) async {
    final req = http.Request(method, Uri.parse('$server$path'));
    req.headers['Accept'] = 'application/json';
    if (auth && _token != null) req.headers['Authorization'] = 'Bearer $_token';
    if (body != null) {
      req.headers['Content-Type'] = 'application/json';
      req.body = jsonEncode(body);
    }
    http.Response res;
    try {
      res = await http.Response.fromStream(await _client.send(req).timeout(const Duration(seconds: 20)));
    } on TimeoutException {
      throw ApiError('The server did not answer. Check your internet connection.');
    } catch (_) {
      throw ApiError('Cannot reach the server. Check your internet connection.');
    }
    if (res.statusCode == 401 && auth) {
      await logout();
      onLoggedOut?.call();
      throw ApiError('Please sign in again', 401);
    }
    if (res.statusCode == 204 || res.body.isEmpty) return null;
    dynamic data;
    try {
      data = jsonDecode(utf8.decode(res.bodyBytes));
    } catch (_) {
      data = null;
    }
    if (res.statusCode >= 400) {
      final d = data is Map ? data['detail'] : null;
      if (d is Map && d['message'] != null) {
        throw ApiError('${d['message']}', res.statusCode, d['code']?.toString(), Map<String, dynamic>.from(d));
      }
      final msg = d is List
          ? d.map((x) => x is Map ? x['msg'] : '$x').join('; ')
          : (d?.toString() ?? 'Server error ${res.statusCode}');
      throw ApiError(msg, res.statusCode);
    }
    return data;
  }
}
