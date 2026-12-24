// "Sign in with Google": asks Google (Android's account picker) for an ID token, which the
// WinSight server checks itself before it signs the user in (POST /api/auth/google).
import 'package:google_sign_in/google_sign_in.dart';

/// The Firebase project's OAuth "Web client" id. Normally empty here: the Android plugin then
/// reads `default_web_client_id`, which the Google services Gradle plugin makes from
/// google-services.json. A build can set it with --dart-define=WINSIGHT_GOOGLE_CLIENT_ID=...
const _serverClientId = String.fromEnvironment('WINSIGHT_GOOGLE_CLIENT_ID');

class GoogleAuthError implements Exception {
  GoogleAuthError(this.message, {this.canceled = false});
  final String message;
  final bool canceled; // the user closed the account picker: nothing to report
  @override
  String toString() => message;
}

class GoogleAuth {
  GoogleAuth._();
  static final GoogleAuth instance = GoogleAuth._();

  /// Tests: returns a token (or throws) instead of opening Google's account picker.
  Future<String> Function()? fake;

  Future<void>? _init;

  Future<String> idToken() async {
    if (fake != null) return fake!();
    final google = GoogleSignIn.instance;
    try {
      await (_init ??= google.initialize(serverClientId: _serverClientId.isEmpty ? null : _serverClientId));
      final account = await google.authenticate();
      final token = account.authentication.idToken;
      if (token == null || token.isEmpty) throw GoogleAuthError('Google did not send a sign-in. Try again.');
      return token;
    } on GoogleSignInException catch (e) {
      throw switch (e.code) {
        GoogleSignInExceptionCode.canceled => GoogleAuthError('Google sign-in was closed', canceled: true),
        GoogleSignInExceptionCode.clientConfigurationError || GoogleSignInExceptionCode.providerConfigurationError =>
          GoogleAuthError('Google sign-in is not set up in this copy of the app (${e.description ?? e.code.name})'),
        GoogleSignInExceptionCode.interrupted || GoogleSignInExceptionCode.uiUnavailable =>
          GoogleAuthError('Google sign-in was interrupted. Try again.'),
        _ => GoogleAuthError('Google sign-in failed: ${e.description ?? e.code.name}'),
      };
    }
  }

  /// Forget the chosen Google account, so the next sign-in asks again (e.g. to pick another).
  Future<void> signOut() async {
    if (fake != null || _init == null) return;
    try {
      await GoogleSignIn.instance.signOut();
    } catch (_) {
      // Signing out of WinSight must not fail because Google's state could not be cleared.
    }
  }
}
