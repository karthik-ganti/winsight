import 'package:flutter/material.dart';

import '../api.dart';
import '../google.dart';
import '../widgets.dart';

class LoginScreen extends StatefulWidget {
  const LoginScreen({super.key, required this.onSignedIn});
  final VoidCallback onSignedIn;
  @override
  State<LoginScreen> createState() => _LoginScreenState();
}

class _LoginScreenState extends State<LoginScreen> {
  final _form = GlobalKey<FormState>();
  final _server = TextEditingController(text: Api.instance.server);
  final _email = TextEditingController();
  final _password = TextEditingController();
  final _name = TextEditingController();
  bool _register = false;
  bool _busy = false;
  bool _showServer = Api.instance.server.isEmpty;
  bool _hide = true;

  @override
  void dispose() {
    for (final c in [_server, _email, _password, _name]) {
      c.dispose();
    }
    super.dispose();
  }

  Future<void> _submit() async {
    if (!_form.currentState!.validate()) return;
    setState(() => _busy = true);
    try {
      await Api.instance.login(_server.text, _email.text, _password.text, register: _register, name: _name.text);
      widget.onSignedIn();
    } catch (e) {
      if (mounted) snack(context, '$e');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  /// Google's account picker, then the server checks the token. The first time for an account
  /// that has a password, the server asks for it once to connect Google to that account.
  Future<void> _google() async {
    if (_server.text.trim().length <= 8) {
      setState(() => _showServer = true);
      return snack(context, 'Enter the address of your WinSight server first');
    }
    setState(() => _busy = true);
    try {
      final token = await GoogleAuth.instance.idToken();
      try {
        await Api.instance.loginWithGoogle(_server.text, token);
      } on ApiError catch (e) {
        if (e.code != 'password_required' || !mounted) rethrow;
        final password = await showDialog<String>(
          context: context,
          builder: (_) => _ConnectGoogleDialog(email: '${e.detail?['email'] ?? ''}'),
        );
        if (password == null) return;
        await Api.instance.loginWithGoogle(_server.text, token, password: password);
      }
      widget.onSignedIn();
    } on GoogleAuthError catch (e) {
      if (!e.canceled && mounted) snack(context, '$e');
    } catch (e) {
      if (mounted) snack(context, '$e');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final k = Tokens.of(context);
    final dark = Theme.of(context).brightness == Brightness.dark;
    return Scaffold(
      body: DecoratedBox(
        decoration: BoxDecoration(
          gradient: LinearGradient(
            begin: Alignment.topCenter,
            end: Alignment.bottomCenter,
            colors: [k.brandSoft, k.bg],
            stops: const [0, .55],
          ),
        ),
        child: SafeArea(
          child: Center(
            child: SingleChildScrollView(
              padding: const EdgeInsets.fromLTRB(20, 28, 20, 24),
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 420),
                child: Form(
                  key: _form,
                  child: AutofillGroup(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        Center(
                          child: DecoratedBox(
                            decoration: BoxDecoration(
                              borderRadius: BorderRadius.circular(18),
                              boxShadow: [
                                BoxShadow(
                                  color: const Color(0xFF1F5FBF).withValues(alpha: dark ? .35 : .45),
                                  blurRadius: 30,
                                  offset: const Offset(0, 12),
                                  spreadRadius: -10,
                                ),
                              ],
                            ),
                            child: Image.asset('assets/icon.png', height: 60),
                          ),
                        ),
                        const SizedBox(height: 14),
                        Text(
                          'WinSight',
                          textAlign: TextAlign.center,
                          style: TextStyle(fontSize: 28, fontWeight: FontWeight.w800, letterSpacing: -.5, color: k.text),
                        ),
                        const SizedBox(height: 4),
                        Text(
                          'Explainable alerts for your Windows PCs',
                          textAlign: TextAlign.center,
                          style: muted(context, 15),
                        ),
                        const SizedBox(height: 24),
                        Card(
                          elevation: 0,
                          child: Padding(
                            padding: const EdgeInsets.fromLTRB(20, 22, 20, 20),
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.stretch,
                              children: [
                                Text(
                                  _register ? 'Create your account' : 'Welcome back',
                                  style: TextStyle(fontSize: 19, fontWeight: FontWeight.w700, color: k.text),
                                ),
                                const SizedBox(height: 18),
                                if (_register) ...[
                                  TextFormField(
                                    controller: _name,
                                    decoration: const InputDecoration(labelText: 'Name'),
                                    autofillHints: const [AutofillHints.name],
                                    textInputAction: TextInputAction.next,
                                  ),
                                  const SizedBox(height: 12),
                                ],
                                TextFormField(
                                  controller: _email,
                                  decoration: const InputDecoration(labelText: 'Email'),
                                  keyboardType: TextInputType.emailAddress,
                                  autofillHints: const [AutofillHints.email],
                                  textInputAction: TextInputAction.next,
                                  validator: (v) => (v ?? '').contains('@') ? null : 'Enter your email',
                                ),
                                const SizedBox(height: 12),
                                TextFormField(
                                  controller: _password,
                                  obscureText: _hide,
                                  decoration: InputDecoration(
                                    labelText: 'Password',
                                    suffixIcon: IconButton(
                                      icon: Icon(_hide ? Icons.visibility_outlined : Icons.visibility_off_outlined),
                                      tooltip: _hide ? 'Show password' : 'Hide password',
                                      onPressed: () => setState(() => _hide = !_hide),
                                    ),
                                  ),
                                  autofillHints: [_register ? AutofillHints.newPassword : AutofillHints.password],
                                  onFieldSubmitted: (_) => _submit(),
                                  validator: (v) => (v ?? '').length >= 8 ? null : 'At least 8 characters',
                                ),
                                const SizedBox(height: 8),
                                if (_showServer)
                                  Padding(
                                    padding: const EdgeInsets.only(top: 4),
                                    child: TextFormField(
                                      controller: _server,
                                      decoration: const InputDecoration(
                                        labelText: 'Server address',
                                        hintText: 'https://your-winsight-server',
                                      ),
                                      keyboardType: TextInputType.url,
                                      // Api.login checks the scheme (https only, except a local server in debug builds).
                                      validator: (v) => (v ?? '').trim().length > 8
                                          ? null
                                          : 'The address of your WinSight server (https://...)',
                                    ),
                                  )
                                else
                                  Align(
                                    alignment: Alignment.centerLeft,
                                    child: TextButton.icon(
                                      style: TextButton.styleFrom(
                                        foregroundColor: k.muted,
                                        padding: const EdgeInsets.symmetric(horizontal: 4),
                                      ),
                                      icon: const Icon(Icons.dns_outlined, size: 16),
                                      onPressed: () => setState(() => _showServer = true),
                                      label: Text(
                                        'Server: ${Uri.tryParse(Api.instance.server)?.host ?? Api.instance.server}',
                                        style: muted(context),
                                      ),
                                    ),
                                  ),
                                const SizedBox(height: 14),
                                FilledButton(
                                  onPressed: _busy ? null : _submit,
                                  style: FilledButton.styleFrom(minimumSize: const Size.fromHeight(50)),
                                  child: _busy
                                      ? const SizedBox(width: 20, height: 20, child: CircularProgressIndicator(strokeWidth: 2))
                                      : Text(_register ? 'Create account' : 'Sign in'),
                                ),
                                const SizedBox(height: 16),
                                Row(
                                  children: [
                                    const Expanded(child: Divider()),
                                    Padding(
                                      padding: const EdgeInsets.symmetric(horizontal: 12),
                                      child: Text('or', style: muted(context)),
                                    ),
                                    const Expanded(child: Divider()),
                                  ],
                                ),
                                const SizedBox(height: 16),
                                GoogleButton(
                                  label: _register ? 'Sign up with Google' : 'Sign in with Google',
                                  onPressed: _busy ? null : _google,
                                ),
                              ],
                            ),
                          ),
                        ),
                        const SizedBox(height: 12),
                        TextButton(
                          onPressed: () => setState(() => _register = !_register),
                          child: Text(_register ? 'Have an account? Sign in' : 'New here? Create an account'),
                        ),
                        const SizedBox(height: 4),
                        Text(
                          'You stay signed in on this phone for 30 days. Use the same account as the website.',
                          textAlign: TextAlign.center,
                          style: muted(context),
                        ),
                      ],
                    ),
                  ),
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// Google's sign-in button for Android: its "G" logo, colours and outline (branding guidelines).
class GoogleButton extends StatelessWidget {
  const GoogleButton({super.key, required this.label, required this.onPressed});
  final String label;
  final VoidCallback? onPressed;

  @override
  Widget build(BuildContext context) {
    final dark = Theme.of(context).brightness == Brightness.dark;
    return OutlinedButton(
      onPressed: onPressed,
      style: OutlinedButton.styleFrom(
        backgroundColor: dark ? const Color(0xFF131314) : Colors.white,
        foregroundColor: dark ? const Color(0xFFE3E3E3) : const Color(0xFF1F1F1F),
        side: BorderSide(color: dark ? const Color(0xFF8E918F) : const Color(0xFF747775)),
        padding: const EdgeInsets.symmetric(vertical: 14, horizontal: 12),
        minimumSize: const Size.fromHeight(50),
        shape: const StadiumBorder(),
        textStyle: Theme.of(context).textTheme.labelLarge?.copyWith(fontSize: 14, fontWeight: FontWeight.w500),
        // Google's guidelines: its logo, 14 sp medium label, pill shape is allowed.
      ),
      child: Row(
        mainAxisAlignment: MainAxisAlignment.center,
        children: [
          Image.asset('assets/google_g.png', width: 20, height: 20),
          const SizedBox(width: 10),
          Flexible(child: Text(label, overflow: TextOverflow.ellipsis)),
        ],
      ),
    );
  }
}

/// Asked once, when Google's email already has a WinSight account with a password.
class _ConnectGoogleDialog extends StatefulWidget {
  const _ConnectGoogleDialog({required this.email});
  final String email;
  @override
  State<_ConnectGoogleDialog> createState() => _ConnectGoogleDialogState();
}

class _ConnectGoogleDialogState extends State<_ConnectGoogleDialog> {
  final _password = TextEditingController();

  @override
  void dispose() {
    _password.dispose();
    super.dispose();
  }

  void _connect() {
    if (_password.text.isNotEmpty) Navigator.pop(context, _password.text);
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: const Text('Connect Google to your account'),
      content: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            '${widget.email.isEmpty ? 'This email' : widget.email} already has a WinSight account. Enter its '
            'password once to connect your Google account. After that, Sign in with Google is enough.',
          ),
          const SizedBox(height: 14),
          TextField(
            controller: _password,
            obscureText: true,
            autofocus: true,
            autofillHints: const [AutofillHints.password],
            decoration: const InputDecoration(labelText: 'WinSight password'),
            onSubmitted: (_) => _connect(),
          ),
        ],
      ),
      actions: [
        TextButton(onPressed: () => Navigator.pop(context), child: const Text('Cancel')),
        FilledButton(onPressed: _connect, child: const Text('Connect')),
      ],
    );
  }
}
