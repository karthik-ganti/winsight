// Instant incident alerts through Firebase Cloud Messaging.
//
// The server sends a short headline (what happened, on which PC, likely cause); Android
// shows it even when the app is closed. Tapping it opens the incident, whose details are
// loaded from the WinSight server, not from Google. Without google-services.json in the
// build, Firebase is absent and the app works without push.
// getToken/onTokenRefresh/deleteToken are marked deprecated in firebase_messaging 17 in favour of
// register()/onRegistered; they still work on Android and keep this code simple.
// ignore_for_file: deprecated_member_use
import 'dart:async';

import 'package:firebase_core/firebase_core.dart';
import 'package:firebase_messaging/firebase_messaging.dart';

import 'api.dart';

class Push {
  static bool available = false;
  static String? lastError;
  static StreamSubscription<String>? _refresh;

  /// [open] opens an incident (from a tapped notification); [foreground] handles an alert
  /// that arrives while the app is on screen (Android does not show those by itself).
  static Future<void> init({
    required void Function(String incidentId) open,
    required void Function(String title, String body, String? incidentId) foreground,
  }) async {
    try {
      await Firebase.initializeApp();
      available = true;
    } catch (e) {
      lastError = 'This build has no Firebase configuration';
      return;
    }
    FirebaseMessaging.onMessage.listen((m) {
      foreground(m.notification?.title ?? 'WinSight alert', m.notification?.body ?? '', m.data['incident_id']);
    });
    FirebaseMessaging.onMessageOpenedApp.listen((m) {
      final id = m.data['incident_id'];
      if (id != null) open(id);
    });
    final first = await FirebaseMessaging.instance.getInitialMessage();
    final id = first?.data['incident_id'];
    if (id != null) open(id);
  }

  /// Ask for notification permission (Android 13+) and tell the server where to push.
  static Future<bool> register() async {
    if (!available || !Api.instance.signedIn) return false;
    try {
      final settings = await FirebaseMessaging.instance.requestPermission();
      if (settings.authorizationStatus == AuthorizationStatus.denied) {
        lastError = 'Notifications are turned off for WinSight in Android settings';
        return false;
      }
      final token = await FirebaseMessaging.instance.getToken();
      if (token == null) return false;
      await Api.instance.post('/api/push/fcm/register', {'token': token});
      _refresh ??= FirebaseMessaging.instance.onTokenRefresh.listen((t) {
        if (Api.instance.signedIn) Api.instance.post('/api/push/fcm/register', {'token': t}).ignore();
      });
      lastError = null;
      return true;
    } catch (e) {
      lastError = '$e';
      return false;
    }
  }

  /// Stop alerts to this phone (sign-out).
  static Future<void> unregister() async {
    if (!available) return;
    try {
      final token = await FirebaseMessaging.instance.getToken();
      if (token != null && Api.instance.signedIn) {
        await Api.instance.post('/api/push/fcm/unregister', {'token': token});
      }
      await FirebaseMessaging.instance.deleteToken();
    } catch (_) {
      // Best effort: the server also drops tokens Google reports as gone.
    }
  }
}
