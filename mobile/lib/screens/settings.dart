import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../api.dart';
import '../labels.dart';
import '../push.dart';
import '../widgets.dart';

const appVersion = '1.1.0';
const appBuild = 4; // pubspec build number: compared with /api/app/latest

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
        return ListView(
          padding: const EdgeInsets.only(bottom: 32),
          children: [
            const _AddDevice(),
            _Notifications(cfg: cfg),
            _Alerts(me: me, cfg: cfg),
            Section(
              title: 'Account',
              children: [
                Text('${me['name'] ?? ''}'.isEmpty ? '${me['email']}' : '${me['name']} · ${me['email']}'),
                const SizedBox(height: 4),
                Text(
                  'Server: ${Uri.tryParse(Api.instance.server)?.host ?? Api.instance.server}',
                  style: muted(context),
                ),
                const SizedBox(height: 4),
                Text(
                  me['google'] != null
                      ? 'Sign in with Google: connected (${me['google']})'
                      : 'Sign in with Google: not connected. To connect it, sign out and choose Sign in with Google.',
                  style: muted(context),
                ),
                const SizedBox(height: 12),
                OutlinedButton.icon(
                  icon: const Icon(Icons.logout),
                  label: const Text('Sign out'),
                  onPressed: onSignOut,
                ),
              ],
            ),
            Center(child: Text('WinSight for Android $appVersion', style: muted(context))),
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
    return Section(
      title: 'Add a Windows PC',
      children: [
        Row(
          children: [
            Expanded(
              child: TextField(
                controller: _name,
                decoration: const InputDecoration(labelText: 'Device name', hintText: 'e.g. My laptop', isDense: true),
                onSubmitted: (_) => _create(),
              ),
            ),
            const SizedBox(width: 10),
            FilledButton(onPressed: _busy ? null : _create, child: const Text('Get code')),
          ],
        ),
        if (_code != null) ...[
          const SizedBox(height: 14),
          const Text('Enrollment code (valid 15 minutes, single use):'),
          const SizedBox(height: 6),
          Row(
            children: [
              SelectableText(
                _code!,
                style: const TextStyle(
                  fontFamily: 'monospace',
                  fontSize: 26,
                  fontWeight: FontWeight.w700,
                  letterSpacing: 4,
                ),
              ),
              IconButton(
                tooltip: 'Copy',
                icon: const Icon(Icons.copy),
                onPressed: () {
                  Clipboard.setData(ClipboardData(text: _code!));
                  snack(context, 'Code copied');
                },
              ),
            ],
          ),
          const SizedBox(height: 6),
          Text(
            'On the PC, open ${Api.instance.server} in a browser, sign in, and download WinSight for Windows '
            'from Settings. When the installer asks, enter that address and this code.',
            style: muted(context),
          ),
        ],
      ],
    );
  }
}

class _Notifications extends StatefulWidget {
  const _Notifications({required this.cfg});
  final Json cfg;
  @override
  State<_Notifications> createState() => _NotificationsState();
}

class _NotificationsState extends State<_Notifications> {
  bool _busy = false;
  bool? _ok;

  Future<void> _enable() async {
    setState(() => _busy = true);
    final ok = await Push.register();
    if (!mounted) return;
    setState(() {
      _busy = false;
      _ok = ok;
    });
    snack(context, ok ? 'Notifications are on for this phone' : (Push.lastError ?? 'Could not turn on notifications'));
  }

  @override
  Widget build(BuildContext context) {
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
    return Section(
      title: 'Phone notifications',
      children: [
        Text(status, style: const TextStyle(fontSize: 13)),
        if (Push.available && serverReady) ...[
          const SizedBox(height: 10),
          OutlinedButton.icon(
            icon: const Icon(Icons.notifications_active_outlined),
            label: const Text('Re-check notifications'),
            onPressed: _busy ? null : _enable,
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

  @override
  void dispose() {
    _chat.dispose();
    super.dispose();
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
    return Section(
      title: 'Other alerts',
      children: [
        TextField(
          controller: _chat,
          keyboardType: TextInputType.number,
          decoration: InputDecoration(
            labelText: 'Telegram chat ID',
            helperText: widget.cfg['telegram'] == true ? null : 'Telegram is not configured on the server',
            isDense: true,
          ),
        ),
        SwitchListTile(
          contentPadding: EdgeInsets.zero,
          value: _email,
          onChanged: (v) => setState(() => _email = v),
          title: Text('E-mail alerts to ${widget.me['email']}'),
          subtitle: widget.cfg['email'] == true ? null : const Text('E-mail is not configured on the server'),
        ),
        Align(
          alignment: Alignment.centerRight,
          child: FilledButton.tonal(onPressed: _save, child: const Text('Save')),
        ),
      ],
    );
  }
}
