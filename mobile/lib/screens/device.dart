// One PC: live metrics, chart, busiest processes (with actions), network, paused programs,
// recent incidents and the history of remote actions.
import 'package:flutter/material.dart';

import '../api.dart';
import '../labels.dart';
import '../widgets.dart';
import 'action.dart';
import 'incidents.dart';

class DeviceScreen extends StatelessWidget {
  const DeviceScreen(this.id, {super.key});
  final String id;

  Future<List<dynamic>> _load() => Future.wait([
    Api.instance.get('/api/devices/$id'),
    Api.instance.list('/api/devices/$id/snapshots?minutes=60'),
    Api.instance.list('/api/incidents?device_id=$id&limit=10'),
    Api.instance.list('/api/devices/$id/commands'),
  ]);

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Device')),
      body: Loader<List<dynamic>>(
        load: _load,
        every: const Duration(seconds: 10),
        builder: (context, r, reload) {
          final d = asMap(r[0]);
          final snaps = asList(r[1]);
          final incs = asList(r[2]);
          final cmds = asList(r[3]);
          final s = asMap(d['status']);
          final procs = asList(s['top_processes']).map(asMap).toList();
          final progs = asList(s['programs']).map(asMap).toList();
          final paused = asList(s['suspended']).map(asMap).toList();
          final talkers = asList(s['top_network']).map(asMap).toList();

          Future<void> act(Json p, [String? preset]) async {
            if (await showActionSheet(context, deviceId: id, proc: p, preset: preset)) await reload();
          }

          return ListView(
            padding: const EdgeInsets.only(bottom: 32),
            children: [
              Section(
                children: [
                  Row(
                    children: [
                      Expanded(
                        child: Text(
                          '${d['name']}',
                          style: Theme.of(context).textTheme.titleLarge?.copyWith(fontWeight: FontWeight.w700),
                        ),
                      ),
                      Pill(d['state'] as String?),
                    ],
                  ),
                  const SizedBox(height: 4),
                  Text(
                    '${d['hostname']} · ${d['os']} · agent ${d['agent_version']} · seen ${ago(d['last_seen'])}',
                    style: muted(context),
                  ),
                  const SizedBox(height: 10),
                  MetricGrid([
                    Metric(pct(s['cpu_pct']), 'CPU'),
                    Metric(pct(s['mem_pct']), 'Memory'),
                    Metric(pct(s['commit_pct']), 'Commit'),
                    Metric(pct01(d['risk']), 'Slowdown risk'),
                  ]),
                  const SizedBox(height: 12),
                  Sparkline(snaps),
                ],
              ),
              if (progs.isNotEmpty)
                Section(
                  title: 'Busiest programs',
                  children: [
                    for (final g in progs)
                      _ProgramRow(g, trailing: canAct(g) ? TextButton(onPressed: () => act(g), child: const Text('Act')) : null),
                    if (progs.any((g) => !canAct(g)))
                      Padding(
                        padding: const EdgeInsets.only(top: 4),
                        child: Text(adminNote, style: muted(context)),
                      ),
                    Theme(
                      data: Theme.of(context).copyWith(dividerColor: Colors.transparent),
                      child: ExpansionTile(
                        title: const Text('Individual processes', style: TextStyle(fontSize: 14)),
                        tilePadding: EdgeInsets.zero,
                        childrenPadding: EdgeInsets.zero,
                        children: [
                          for (final p in procs)
                            _ProcRow(
                              p,
                              trailing: canAct(p) ? TextButton(onPressed: () => act(p), child: const Text('Act')) : null,
                            ),
                        ],
                      ),
                    ),
                  ],
                )
              else
                Section(
                  title: 'Busiest processes',
                  children: [
                    if (procs.isEmpty) Text('No data yet.', style: muted(context)),
                    for (final p in procs)
                      _ProcRow(
                        p,
                        trailing: canAct(p) ? TextButton(onPressed: () => act(p), child: const Text('Act')) : null,
                      ),
                  ],
                ),
              if (s['net_sent_bps'] != null || s['net_recv_bps'] != null || talkers.isNotEmpty)
                Section(
                  title: 'Network',
                  children: [
                    MetricGrid([
                      Metric(rate(s['net_sent_bps']), 'Upload'),
                      Metric(rate(s['net_recv_bps']), 'Download'),
                    ]),
                    for (final t in talkers)
                      ListTile(
                        dense: true,
                        contentPadding: EdgeInsets.zero,
                        title: Text('${t['name']}'),
                        subtitle: Text(
                          'PID ${t['pid']} · ${t['remote_ips_60s']} addresses/min'
                          '${(t['half_open'] as num? ?? 0) > 0 ? ' (${t['half_open']} unanswered)' : ''}',
                        ),
                        trailing: Text(rate(t['net_bps'])),
                      ),
                    if (talkers.isNotEmpty)
                      Text('Only counts leave this PC, never the addresses themselves.', style: muted(context)),
                  ],
                ),
              if (paused.isNotEmpty)
                Section(
                  title: 'Paused by WinSight',
                  subtitle: 'These programs are suspended. Resume them when the PC has recovered, or end them.',
                  children: [
                    for (final p in paused)
                      _ProcRow(
                        p,
                        trailing: Row(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            TextButton(onPressed: () => act(p, 'resume'), child: const Text('Resume')),
                            TextButton(
                              onPressed: () => act(p, 'terminate'),
                              style: TextButton.styleFrom(foregroundColor: const Color(0xFFC62F3A)),
                              child: const Text('End'),
                            ),
                          ],
                        ),
                      ),
                  ],
                ),
              Section(
                title: 'Recent incidents',
                children: [
                  if (incs.isEmpty) Text('None.', style: muted(context)),
                  for (final i in incs) IncidentTile(asMap(i), onChanged: reload),
                ],
              ),
              Section(title: 'Remote actions', children: [CommandList(cmds)]),
              Center(
                child: TextButton.icon(
                  icon: const Icon(Icons.delete_outline),
                  label: const Text('Remove this device'),
                  onPressed: () => _remove(context, d),
                ),
              ),
            ],
          );
        },
      ),
    );
  }

  Future<void> _remove(BuildContext context, Json d) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: Text('Remove ${d['name']}?'),
        content: const Text('The agent will stop reporting to this account.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Remove')),
        ],
      ),
    );
    if (ok != true || !context.mounted) return;
    try {
      await Api.instance.delete('/api/devices/$id');
      if (context.mounted) Navigator.of(context).pop();
    } catch (e) {
      if (context.mounted) snack(context, '$e');
    }
  }
}

/// One program (all its processes together): the name people know, what it is, file name, count, totals.
class _ProgramRow extends StatelessWidget {
  const _ProgramRow(this.g, {this.trailing});
  final Json g;
  final Widget? trailing;

  @override
  Widget build(BuildContext context) {
    final count = (g['count'] as num?) ?? 1;
    return ListTile(
      dense: true,
      contentPadding: EdgeInsets.zero,
      title: Wrap(
        spacing: 6,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: [
          Text(progName(g), style: const TextStyle(fontWeight: FontWeight.w600)),
          if (!canAct(g)) LockChip(lockLabel(g), note: '${g['note'] ?? adminNote}'),
        ],
      ),
      subtitle: Text(
        [
          if (about(g).isNotEmpty) about(g),
          [
            '${g['name']}${count > 1 ? ' · $count processes' : ''}',
            'CPU ${pct(g['total_cpu_pct'] ?? g['cpu_pct'])}',
            mem(g['total_private_mb'] ?? g['private_mb']),
          ].join(' · '),
        ].join('\n'),
      ),
      trailing: trailing,
    );
  }
}

class _ProcRow extends StatelessWidget {
  const _ProcRow(this.p, {this.trailing});
  final Json p;
  final Widget? trailing;

  @override
  Widget build(BuildContext context) {
    final role = [
      if (p['role_label'] != null) '${p['role_label']}',
      if (p['tab_label'] != null) '${p['tab_label']}',
    ].join(': ');
    return ListTile(
      dense: true,
      contentPadding: EdgeInsets.zero,
      title: Wrap(
        spacing: 6,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: [
          Text(progName(p), overflow: TextOverflow.ellipsis),
          if (!canAct(p)) LockChip(lockLabel(p), note: '${p['note'] ?? adminNote}'),
        ],
      ),
      subtitle: Text(
        [
          if (exeName(p).isNotEmpty) exeName(p),
          'PID ${p['pid']}',
          if (((p['count'] as num?) ?? 1) > 1) '${p['count']} processes',
          if (p['cpu_pct'] is num) 'CPU ${pct(p['cpu_pct'])}',
          if (p['private_mb'] is num) mem(p['private_mb']),
          if (role.isNotEmpty) role,
        ].join(' · '),
      ),
      trailing: trailing,
    );
  }
}

/// History of remote actions and whether the PC recovered afterwards.
class CommandList extends StatelessWidget {
  const CommandList(this.cmds, {super.key});
  final List<dynamic> cmds;

  @override
  Widget build(BuildContext context) {
    if (cmds.isEmpty) return Text('No actions yet.', style: muted(context));
    return Column(
      children: [
        for (final c in cmds.map(asMap))
          ListTile(
            dense: true,
            contentPadding: EdgeInsets.zero,
            leading: Icon(_icon(c['status'] as String?), color: _color(c['status'] as String?)),
            title: Text(
              '${actions[c['action']]?.split(' (').first ?? c['action']}: ${asMap(c['target'])['name']} '
              '(${asMap(c['target'])['pid']})${asMap(c['target'])['site'] != null ? ' · ${asMap(c['target'])['site']}' : ''}',
            ),
            subtitle: Text(
              [
                '${c['status']}',
                if ((asMap(c['result'])['detail'] ?? '') != '') '${asMap(c['result'])['detail']}',
                if (asMap(c['result'])['recovered'] == true) 'recovered',
                if (asMap(c['result'])['recovered'] == false) 'not recovered yet',
                ago(c['created_at']),
              ].join(' · '),
            ),
          ),
      ],
    );
  }

  static IconData _icon(String? s) => switch (s) {
    'succeeded' => Icons.check_circle,
    'failed' || 'rejected' => Icons.error,
    'expired' => Icons.timer_off,
    _ => Icons.schedule,
  };
  static Color _color(String? s) => switch (s) {
    'succeeded' => const Color(0xFF1B8A5A),
    'failed' || 'rejected' => const Color(0xFFC62F3A),
    _ => const Color(0xFF8A94A6),
  };
}
