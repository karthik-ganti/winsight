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

  Future<(List<dynamic>, List<dynamic>)> _load() async {
    final r = await Future.wait([
      Api.instance.list('/api/devices'),
      Api.instance.list('/api/incidents?status=open&limit=20'),
    ]);
    return (r[0], r[1]);
  }

  @override
  Widget build(BuildContext context) {
    return Loader<(List<dynamic>, List<dynamic>)>(
      load: _load,
      every: const Duration(seconds: 10),
      builder: (context, data, reload) {
        final (devices, open) = data;
        final names = {for (final d in devices) asMap(d)['id']: asMap(d)['name']};
        return ListView(
          padding: const EdgeInsets.only(bottom: 24),
          children: [
            const UpdateBanner(),
            if (open.isNotEmpty)
              Section(
                title: 'Open incidents',
                children: [
                  for (final i in open)
                    IncidentTile(asMap(i), deviceName: names[asMap(i)['device_id']], onChanged: reload),
                ],
              ),
            if (devices.isEmpty)
              Section(
                children: [
                  const Text('No devices yet.'),
                  const SizedBox(height: 8),
                  Text(
                    'Get an enrollment code and install the WinSight agent on your Windows PC.',
                    style: muted(context),
                  ),
                  const SizedBox(height: 10),
                  FilledButton.tonalIcon(
                    onPressed: onAddDevice,
                    icon: const Icon(Icons.add),
                    label: const Text('Add a device'),
                  ),
                ],
              ),
            for (final d in devices) _DeviceCard(asMap(d), onChanged: reload),
          ],
        );
      },
    );
  }
}

class _DeviceCard extends StatelessWidget {
  const _DeviceCard(this.d, {required this.onChanged});
  final Json d;
  final Reload onChanged;

  @override
  Widget build(BuildContext context) {
    final s = asMap(d['status']);
    return Card(
      margin: const EdgeInsets.fromLTRB(12, 6, 12, 6),
      clipBehavior: Clip.antiAlias,
      child: InkWell(
        onTap: () async {
          await Navigator.of(context).push(MaterialPageRoute(builder: (_) => DeviceScreen(d['id'] as String)));
          onChanged();
        },
        child: Padding(
          padding: const EdgeInsets.all(14),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  const Icon(Icons.computer, size: 20),
                  const SizedBox(width: 8),
                  Expanded(
                    child: Text(
                      '${d['name']}',
                      style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 16),
                      overflow: TextOverflow.ellipsis,
                    ),
                  ),
                  Pill(d['state'] as String?),
                ],
              ),
              const SizedBox(height: 4),
              Text('${d['hostname']} · seen ${ago(d['last_seen'])}', style: muted(context)),
              const SizedBox(height: 10),
              MetricGrid([
                Metric(pct(s['cpu_pct']), 'CPU'),
                Metric(pct(s['mem_pct']), 'Memory'),
                Metric(pct(s['disk_busy_pct']), 'Disk'),
                Metric(pct01(d['risk']), 'Risk'),
              ]),
            ],
          ),
        ),
      ),
    );
  }
}
