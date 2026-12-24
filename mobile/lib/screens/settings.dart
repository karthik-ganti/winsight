// Settings: add a PC, how WinSight reaches you, and the account.
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../api.dart';
import '../labels.dart';
import '../push.dart';
import '../widgets.dart';

const appVersion = '1.2.0';
const appBuild = 5; // pubspec build number: compared with /api/app/latest

class SettingsTab extends StatelessWidget {
  const SettingsTab({super.key, required this.onSignOut});
  final VoidCallback onSignOut;

  Future<(Json, Json)> _load() async {
    final r = await Future.wait([Api.instance.get('/api/me'), Api.instance.get('/api/config')]);
    return (asMap(r[0]), asMap(r[1]));
  }

  @override
  Widget build(BuildContext context) {
    return Loader<(Json, Json)>(
      load: _load,
      builder: (context, data, reload) {
        final (me, cfg) = data;
        final k = Tokens.of(context);
        return ListView(
          padding: page,
          children: [
            const PageHead('Settings', lede: 'Add PCs, choose how WinSight reaches you, and manage your account.'),
            const _AddDevice(),
            _Alerts(me: me, cfg: cfg),
            Section(
              title: 'Account',
              icon: Icons.person_outline_rounded,
              children: [
                Text.rich(
                  TextSpan(
                    children: [
                      const TextSpan(text: 'Logged in as '),
                      TextSpan(text: '${me['email']}', style: const TextStyle(fontWeight: FontWeight.w700)),
                    ],
                  ),
                  style: TextStyle(fontSize: 14.5, color: k.text),
                ),
                const SizedBox(height: 4),
                Text('Server: ${Uri.tryParse(Api.instance.server)?.host ?? Api.instance.server}', style: muted(context)),
                const SizedBox(height: 2),
                Text(
                  me['google'] != null
                      ? 'Sign in with Google: connected (${me['google']})'
                      : 'Sign in with Google: not connected. To connect it, log out and choose Sign in with Google.',
                  style: muted(context),
                ),
                const SizedBox(height: 14),
                OutlinedButton.icon(
                  icon: const Icon(Icons.logout_rounded, size: 20),
                  label: const Text('Log out'),
                  onPressed: onSignOut,
                ),
              ],
            ),
            const SizedBox(height: 4),
            Center(child: Text('WinSight for Android $appVersion', style: muted(context, 12.5))),
          ],
        );
      },
    );
  }
}

class _AddDevice extends StatefulWidget {
  const _AddDevice();
  @override
  State<_AddDevice> createState() => _AddDeviceState();
}

class _AddDeviceState extends State<_AddDevice> {
  final _name = TextEditingController();
  String? _code;
  bool _busy = false;

  @override
  void dispose() {
    _name.dispose();
    super.dispose();
  }

  Future<void> _create() async {
    if (_name.text.trim().isEmpty) return snack(context, 'Give the PC a name, e.g. My laptop');
    setState(() => _busy = true);
    try {
      final r = asMap(await Api.instance.post('/api/devices/enroll-code', {'device_name': _name.text.trim()}));
      setState(() => _code = r['code'] as String?);
    } catch (e) {
      if (mounted) snack(context, '$e');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final k = Tokens.of(context);
    return Section(
      title: 'Add a Windows PC',
      icon: Icons.add_rounded,
      subtitle: 'Name the PC, get a one-time code, then install WinSight on it.',
      children: [
        Row(
          children: [
            Expanded(
              child: TextField(
                controller: _name,
                decoration: const InputDecoration(hintText: 'PC name, e.g. My laptop', isDense: true),
                textInputAction: TextInputAction.done,
                onSubmitted: (_) => _create(),
              ),
            ),
            const SizedBox(width: 10),
            FilledButton(onPressed: _busy ? null : _create, child: const Text('Get code')),
          ],
        ),
        if (_code != null) ...[
          const SizedBox(height: 16),
          Text('Your code (valid for 15 minutes, works once):', style: muted(context)),
          const SizedBox(height: 6),
          Container(
            padding: const EdgeInsets.fromLTRB(16, 6, 6, 6),
            decoration: BoxDecoration(color: k.sunken, borderRadius: BorderRadius.circular(12)),
            child: Row(
              children: [
                Expanded(
                  child: SelectableText(
                    _code!,
                    style: TextStyle(
                      fontFamily: 'monospace',
                      fontSize: 26,
                      fontWeight: FontWeight.w700,
                      letterSpacing: 4,
                      color: k.text,
                    ),
                  ),
                ),
                IconButton(
                  tooltip: 'Copy',
                  icon: const Icon(Icons.content_copy_rounded),
                  onPressed: () {
                    Clipboard.setData(ClipboardData(text: _code!));
                    snack(context, 'Code copied');
                  },
                ),
              ],
            ),
          ),
          const SizedBox(height: 8),
          Text(
            'On the PC, open ${Api.instance.server} in a browser, sign in, and download WinSight for Windows '
            'from Settings. When the installer asks, enter that address and this code.',
            style: muted(context, 13.5),
          ),
        ],
      ],
    );
  }
}

class _Alerts extends StatefulWidget {
  const _Alerts({required this.me, required this.cfg});
  final Json me;
  final Json cfg;
  @override
  State<_Alerts> createState() => _AlertsState();
}

class _AlertsState extends State<_Alerts> {
  late final _chat = TextEditingController(text: '${widget.me['telegram_chat_id'] ?? ''}');
  late bool _email = widget.me['email_alerts'] == true;
  bool _busy = false;
  bool? _ok;

  @override
  void dispose() {
    _chat.dispose();
    super.dispose();
  }

  Future<void> _recheck() async {
    setState(() => _busy = true);
    final ok = await Push.register();
    if (!mounted) return;
    setState(() {
      _busy = false;
      _ok = ok;
    });
    snack(context, ok ? 'Notifications are on for this phone' : (Push.lastError ?? 'Could not turn on notifications'));
  }

  Future<void> _save() async {
    try {
      await Api.instance.put('/api/me/alerts', {'telegram_chat_id': _chat.text, 'email_alerts': _email});
      if (mounted) snack(context, 'Saved');
    } catch (e) {
      if (mounted) snack(context, '$e');
    }
  }

  @override
  Widget build(BuildContext context) {
    final k = Tokens.of(context);
    final serverReady = widget.cfg['app_push'] == true;
    final String status;
    if (!Push.available) {
      status = 'This copy of the app was built without Firebase, so alerts appear only while the app is open.';
    } else if (!serverReady) {
      status = 'The server is not set up to send app notifications yet (it needs a Firebase key).';
    } else if (_ok == false) {
      status = Push.lastError ?? 'Notifications could not be turned on.';
    } else {
      status =
          'Incident alerts arrive on this phone instantly, even when the app is closed. They show only the '
          'headline; details load from your server when you open them.';
    }
    final title = TextStyle(fontWeight: FontWeight.w600, fontSize: 15, color: k.text);
    return Section(
      title: 'Alerts',
      icon: Icons.notifications_none_rounded,
      children: [
        Text('Phone notifications', style: title),
        const SizedBox(height: 2),
        Text(status, style: muted(context, 13.5)),
        if (Push.available && serverReady)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: OutlinedButton.icon(
              icon: const Icon(Icons.notifications_active_outlined, size: 20),
              label: const Text('Re-check notifications'),
              onPressed: _busy ? null : _recheck,
            ),
          ),
        const Divider(height: 28),
        Row(
          children: [
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text('E-mail alerts', style: title),
                  Text(
                    'To ${widget.me['email']}${widget.cfg['email'] == true ? '' : ' (e-mail is not configured on the server)'}',
                    style: muted(context, 13.5),
                  ),
                ],
              ),
            ),
            const SizedBox(width: 12),
            Switch(value: _email, onChanged: (v) => setState(() => _email = v)),
          ],
        ),
        const Divider(height: 28),
        TextField(
          controller: _chat,
          keyboardType: TextInputType.number,
          decoration: InputDecoration(
            labelText: 'Telegram chat ID',
            helperText: widget.cfg['telegram'] == true
                ? 'Message the WinSight bot on Telegram, then paste the chat ID it replies with.'
                : 'Telegram is not configured on the server',
            helperMaxLines: 2,
            isDense: true,
          ),
        ),
        const SizedBox(height: 12),
        Align(
          alignment: Alignment.centerRight,
          child: FilledButton(onPressed: _save, child: const Text('Save')),
        ),
      ],
    );
  }
}
