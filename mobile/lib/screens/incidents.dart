import 'package:flutter/material.dart';

import '../api.dart';
import '../labels.dart';
import '../widgets.dart';
import 'incident.dart';

class IncidentsTab extends StatelessWidget {
  const IncidentsTab({super.key});

  Future<(List<dynamic>, Map<dynamic, dynamic>)> _load() async {
    final r = await Future.wait([Api.instance.list('/api/incidents?limit=100'), Api.instance.list('/api/devices')]);
    return (r[0], {for (final d in r[1]) asMap(d)['id']: asMap(d)['name']});
  }

  @override
  Widget build(BuildContext context) {
    return Loader<(List<dynamic>, Map<dynamic, dynamic>)>(
      load: _load,
      every: const Duration(seconds: 30),
      builder: (context, data, reload) {
        final (incs, names) = data;
        if (incs.isEmpty) {
          return ListView(
            children: const [
              Padding(
                padding: EdgeInsets.all(32),
                child: Center(child: Text('No incidents recorded.')),
              ),
            ],
          );
        }
        return ListView.separated(
          padding: const EdgeInsets.symmetric(vertical: 8),
          itemCount: incs.length,
          separatorBuilder: (_, _) => const Divider(height: 1, indent: 16, endIndent: 16),
          itemBuilder: (context, n) {
            final i = asMap(incs[n]);
            return IncidentTile(i, deviceName: names[i['device_id']], onChanged: reload);
          },
        );
      },
    );
  }
}

class IncidentTile extends StatelessWidget {
  const IncidentTile(this.i, {super.key, this.deviceName, required this.onChanged});
  final Json i;
  final dynamic deviceName;
  final Reload onChanged;

  @override
  Widget build(BuildContext context) {
    final uncertain = i['uncertain'] == true && i['cause'] != 'normal';
    final network = i['kind'] == 'network';
    return ListTile(
      contentPadding: const EdgeInsets.symmetric(horizontal: 16),
      leading: Icon(
        network ? Icons.lan : (i['kind'] == 'predicted' ? Icons.timeline : Icons.speed),
        color: stateColor(context, i['status'] as String?),
      ),
      title: Text(kindText(i['kind'] as String?), style: const TextStyle(fontWeight: FontWeight.w600)),
      subtitle: Text(
        '${causeText(i)}${uncertain ? ' (uncertain)' : ''}\n'
        '${deviceName != null ? '$deviceName · ' : ''}${ago(i['started_at'])}',
        maxLines: 3,
        overflow: TextOverflow.ellipsis,
      ),
      isThreeLine: true,
      trailing: Pill(i['status'] as String?),
      onTap: () async {
        await Navigator.of(context).push(MaterialPageRoute(builder: (_) => IncidentScreen(i['id'] as String)));
        onChanged();
      },
    );
  }
}
