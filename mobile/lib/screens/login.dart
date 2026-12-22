import 'package:flutter/material.dart';

import '../api.dart';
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

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    return Scaffold(
      body: SafeArea(
        child: Center(
          child: SingleChildScrollView(
            padding: const EdgeInsets.all(24),
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 420),
              child: Form(
                key: _form,
                child: AutofillGroup(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      Image.asset('assets/icon.png', height: 64),
                      const SizedBox(height: 12),
                      Text(
                        'WinSight',
                        textAlign: TextAlign.center,
                        style: t.headlineMedium?.copyWith(fontWeight: FontWeight.w800),
                      ),
                      Text(
                        'Explainable alerts for your Windows PCs',
                        textAlign: TextAlign.center,
                        style: muted(context),
                      ),
                      const SizedBox(height: 28),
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
                            icon: Icon(_hide ? Icons.visibility : Icons.visibility_off),
                            tooltip: _hide ? 'Show password' : 'Hide password',
                            onPressed: () => setState(() => _hide = !_hide),
                          ),
                        ),
                        autofillHints: [_register ? AutofillHints.newPassword : AutofillHints.password],
                        onFieldSubmitted: (_) => _submit(),
                        validator: (v) => (v ?? '').length >= 8 ? null : 'At least 8 characters',
                      ),
                      const SizedBox(height: 12),
                      if (_showServer)
                        TextFormField(
                          controller: _server,
                          decoration: const InputDecoration(
                            labelText: 'Server address',
                            hintText: 'https://your-winsight-server',
                          ),
                          keyboardType: TextInputType.url,
                          // Api.login checks the scheme (https only, except a local server in debug builds).
                          validator: (v) =>
                              (v ?? '').trim().length > 8 ? null : 'The address of your WinSight server (https://...)',
                        )
                      else
                        Align(
                          alignment: Alignment.centerLeft,
                          child: TextButton(
                            onPressed: () => setState(() => _showServer = true),
                            child: Text(
                              'Server: ${Uri.tryParse(Api.instance.server)?.host ?? Api.instance.server}',
                              style: muted(context),
                            ),
                          ),
                        ),
                      const SizedBox(height: 20),
                      FilledButton(
                        onPressed: _busy ? null : _submit,
                        style: FilledButton.styleFrom(padding: const EdgeInsets.symmetric(vertical: 14)),
                        child: _busy
                            ? const SizedBox(width: 20, height: 20, child: CircularProgressIndicator(strokeWidth: 2))
                            : Text(_register ? 'Create account' : 'Sign in'),
                      ),
                      const SizedBox(height: 8),
                      TextButton(
                        onPressed: () => setState(() => _register = !_register),
                        child: Text(_register ? 'Have an account? Sign in' : 'New here? Create an account'),
                      ),
                      const SizedBox(height: 8),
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
    );
  }
}
