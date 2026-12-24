// Every incident, newest first, grouped by day, with an All / Open / Resolved filter.
import 'package:flutter/material.dart';

import '../api.dart';
import '../labels.dart';
import '../widgets.dart';
import 'incident.dart';

class IncidentsTab extends StatefulWidget {
  const IncidentsTab({super.key});

  @override
  State<IncidentsTab> createState() => _IncidentsTabState();
}

class _IncidentsTabState extends State<IncidentsTab> {
  static String _filter = 'all'; // kept while the app runs, like the website

  Future<(List<Json>, Map<dynamic, dynamic>)> _load() async {
    final r = await Future.wait([Api.instance.list('/api/incidents?limit=100'), Api.instance.list('/api/devices')]);
    final incs = r[0].map(asMap).toList();
    openIncidents.value = incs.where((i) => i['status'] == 'open').length;
    return (incs, {for (final d in r[1].map(asMap)) d['id']: d['name']});
  }

  bool _shown(Json i) => switch (_filter) {
    'open' => i['status'] == 'open' || i['status'] == 'acknowledged',
    'resolved' => i['status'] == 'resolved',
    _ => true,
  };

  @override
  Widget build(BuildContext context) {
    return Loader<(List<Json>, Map<dynamic, dynamic>)>(
      load: _load,
      every: const Duration(seconds: 30),
      builder: (context, data, reload) {
        final (incs, names) = data;
        final open = incs.where((i) => i['status'] == 'open').length;
        final list = incs.where(_shown).toList();
        final groups = <(String, List<Json>)>[];
        for (final i in list) {
          final d = day(i['started_at']);
          if (groups.isEmpty || groups.last.$1 != d) groups.add((d, []));
          groups.last.$2.add(i);
        }
        return ListView(
          padding: page,
          children: [
            PageHead(
              'Incidents',
              lede: incs.isEmpty ? 'Everything WinSight finds shows up here.' : '${plural(incs.length, 'incident')} · $open open',
              below: Seg<String>(
                options: const [('all', 'All'), ('open', 'Open'), ('resolved', 'Resolved')],
                value: _filter,
                onChanged: (v) => setState(() => _filter = v),
              ),
            ),
            Card(
              child: Padding(
                padding: const EdgeInsets.fromLTRB(16, 14, 16, 8),
                child: list.isEmpty
                    ? EmptyState(
                        Icons.check_rounded,
                        incs.isEmpty ? 'No incidents yet' : 'Nothing here',
                        text: incs.isEmpty
                            ? 'When a PC slows down or WinSight predicts it will, the details appear here.'
                            : 'No incidents match this filter.',
                      )
                    : Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          for (var g = 0; g < groups.length; g++) ...[
                            GroupLabel(groups[g].$1, first: g == 0),
                            for (final i in groups[g].$2)
                              IncidentTile(i, deviceName: names[i['device_id']], onChanged: reload),
                          ],
                        ],
                      ),
              ),
            ),
          ],
        );
      },
    );
  }
}

/// One incident as a row: what it was, where and when, and its status.
class IncidentTile extends StatelessWidget {
  const IncidentTile(this.i, {super.key, this.deviceName, required this.onChanged});
  final Json i;
  final dynamic deviceName;
  final Reload onChanged;

  @override
  Widget build(BuildContext context) {
    final k = Tokens.of(context);
    final unsure = i['uncertain'] == true && i['cause'] != 'normal';
    final meta = [
      kindText(i['kind'] as String?),
      if (deviceName != null) '$deviceName',
      ago(i['started_at']),
      if (unsure) 'not certain',
    ].join(' · ');
    return InkWell(
      borderRadius: BorderRadius.circular(12),
      onTap: () async {
        await Navigator.of(context).push(MaterialPageRoute(builder: (_) => IncidentScreen(i['id'] as String)));
        onChanged();
      },
      child: Padding(
        padding: const EdgeInsets.symmetric(vertical: 10),
        child: Row(
          children: [
            ToneTile(kindIcon(i['kind']), tone: incidentTone(i), size: 38),
            const SizedBox(width: 12),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    causeText(i),
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(fontWeight: FontWeight.w600, fontSize: 15, height: 1.35, color: k.text),
                  ),
                  const SizedBox(height: 1),
                  Text(meta, style: muted(context)),
                ],
              ),
            ),
            const SizedBox(width: 8),
            statusChip(i['status']),
            Icon(Icons.chevron_right_rounded, size: 20, color: k.faint),
          ],
        ),
      ),
    );
  }
}
