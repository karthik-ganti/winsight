// Home: what needs attention, then one card per PC with a plain-language headline.
import 'package:flutter/material.dart';

import '../api.dart';
import '../labels.dart';
import '../update.dart';
import '../widgets.dart';
import 'device.dart';
import 'incidents.dart';

class DevicesTab extends StatelessWidget {
  const DevicesTab({super.key, required this.onAddDevice});
  final VoidCallback onAddDevice;

  Future<(List<Json>, List<Json>)> _load() async {
    final r = await Future.wait([
      Api.instance.list('/api/devices'),
      Api.instance.list('/api/incidents?status=open&limit=20'),
    ]);
    final open = r[1].map(asMap).where((i) => i['status'] == 'open').toList();
    openIncidents.value = open.length;
    return (r[0].map(asMap).toList(), open);
  }

  @override
  Widget build(BuildContext context) {
    return Loader<(List<Json>, List<Json>)>(
      load: _load,
      every: const Duration(seconds: 10),
      builder: (context, data, reload) {
        final (devices, open) = data;
        final names = {for (final d in devices) d['id']: d['name']};
        final firstOpen = <dynamic, Json>{};
        for (final i in open) {
          firstOpen.putIfAbsent(i['device_id'], () => i);
        }
        final looks = [
          for (final d in devices)
            (
              d,
              health(
                state: d['state'] as String?,
                online: d['online'] as bool?,
                risk: d['risk'],
                programs: asList(asMap(d['status'])['programs']),
                incident: firstOpen[d['id']],
                lastSeen: d['last_seen'],
              ),
            ),
        ];
        final online = devices.where((d) => d['online'] == true).length;
        final attention = looks.where((l) => l.$2.tone == Tone.warn || l.$2.tone == Tone.bad).length;
        return ListView(
          padding: page,
          children: [
            const UpdateBanner(),
            PageHead(
              'Devices',
              lede: devices.isEmpty
                  ? 'Watch your Windows PCs from anywhere.'
                  : '$online of ${plural(devices.length, 'PC')} online · '
                        '${attention > 0 ? '$attention need${attention == 1 ? 's' : ''} attention' : 'all healthy'}',
              trailing: OutlinedButton.icon(
                onPressed: onAddDevice,
                icon: const Icon(Icons.add_rounded, size: 20),
                label: const Text('Add a PC'),
              ),
            ),
            if (open.isNotEmpty)
              Section(
                title: 'Needs attention',
                icon: Icons.warning_amber_rounded,
                trailing: ToneChip('${open.length} open', Tone.bad),
                children: [
                  for (final i in open) IncidentTile(i, deviceName: names[i['device_id']], onChanged: reload),
                ],
              ),
            if (devices.isEmpty)
              Card(
                child: EmptyState(
                  Icons.laptop_rounded,
                  'No PCs yet',
                  text: 'Install WinSight on a Windows PC and link it with a one-time code.',
                  action: FilledButton.icon(
                    onPressed: onAddDevice,
                    icon: const Icon(Icons.add_rounded),
                    label: const Text('Add your first PC'),
                  ),
                ),
              ),
            for (final (d, h) in looks) _DeviceCard(d, h, onChanged: reload),
          ],
        );
      },
    );
  }
}

class _DeviceCard extends StatelessWidget {
  const _DeviceCard(this.d, this.h, {required this.onChanged});
  final Json d;
  final Health h;
  final Reload onChanged;

  @override
  Widget build(BuildContext context) {
    final k = Tokens.of(context);
    final s = asMap(d['status']);
    return Card(
      margin: const EdgeInsets.only(bottom: 14),
      clipBehavior: Clip.antiAlias,
      child: InkWell(
        onTap: () async {
          await Navigator.of(context).push(MaterialPageRoute(builder: (_) => DeviceScreen(d['id'] as String)));
          onChanged();
        },
        child: Padding(
          padding: const EdgeInsets.all(16),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  ToneTile(pcIcon(d), tone: h.tone, size: 40),
                  const SizedBox(width: 12),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          '${d['name']}',
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: TextStyle(fontWeight: FontWeight.w700, fontSize: 16.5, color: k.text, letterSpacing: -.1),
                        ),
                        Text.rich(
                          TextSpan(
                            children: [
                              if (d['online'] == true) ...[liveSpan(context), const TextSpan(text: ' · ')],
                              TextSpan(text: 'seen ${ago(d['last_seen'])}'),
                            ],
                          ),
                          style: muted(context),
                        ),
                      ],
                    ),
                  ),
                  const SizedBox(width: 8),
                  ToneChip(h.chip, h.tone),
                ],
              ),
              const SizedBox(height: 14),
              Text(
                h.title,
                style: TextStyle(fontWeight: FontWeight.w700, fontSize: 15, color: k.text),
              ),
              const SizedBox(height: 2),
              Text(h.text, style: muted(context, 13.5)),
              const SizedBox(height: 12),
              Opacity(
                opacity: h.tone == Tone.off ? .45 : 1,
                child: Meters([
                  ('CPU', asNum(s['cpu_pct']), null),
                  ('Memory', asNum(s['mem_pct']), null),
                  ('Disk', asNum(s['disk_busy_pct']), null),
                ], compact: true),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
