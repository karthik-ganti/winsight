// "A new version is available": the server says which app build /download/app serves
// (GET /api/app/latest); when it is newer than this one, a card offers the download.
import 'package:flutter/material.dart';
import 'package:url_launcher/url_launcher.dart';

import 'api.dart';
import 'labels.dart';
import 'screens/settings.dart' show appBuild, appVersion;
import 'widgets.dart';

class UpdateBanner extends StatefulWidget {
  const UpdateBanner({super.key});

  @override
  State<UpdateBanner> createState() => _UpdateBannerState();
}

class _UpdateBannerState extends State<UpdateBanner> {
  static Json? _latest; // checked once per app start, not on every refresh of the home screen
  static bool _checked = false;

  @override
  void initState() {
    super.initState();
    if (!_checked) _check();
  }

  Future<void> _check() async {
    _checked = true;
    try {
      final r = asMap(await Api.instance.get('/api/app/latest'));
      if (mounted) setState(() => _latest = r);
    } catch (_) {
      // older server or no version published: say nothing
    }
  }

  @override
  Widget build(BuildContext context) {
    final l = _latest;
    final build = (l?['build'] as num?) ?? 0;
    if (l == null || build <= appBuild) return const SizedBox.shrink();
    return Section(
      title: 'Update available',
      children: [
        Text('WinSight ${l['version']} is available. You have $appVersion.'),
        const SizedBox(height: 6),
        Text(
          'Tap Download, then open the downloaded file and tap Install. If your phone saved it as '
          '"WinSight (1).apk", open that newest one. You stay signed in.',
          style: muted(context),
        ),
        const SizedBox(height: 10),
        FilledButton.icon(
          icon: const Icon(Icons.system_update),
          label: const Text('Download update'),
          onPressed: () async {
            final ok = await launchUrl(
              Uri.parse('${Api.instance.server}${l['url'] ?? '/download/app'}'),
              mode: LaunchMode.externalApplication,
            );
            if (!ok && context.mounted) snack(context, 'Open ${Api.instance.server}/download/app in your browser.');
          },
        ),
      ],
    );
  }
}
