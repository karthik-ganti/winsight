// One PC: how it is doing in one line, live bars and the last hour, the busiest programs (with
// actions), paused programs, network, recent incidents and the remote actions taken.
import 'package:flutter/material.dart';

import '../api.dart';
import '../labels.dart';
import '../widgets.dart';
import 'action.dart';
import 'incident.dart';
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
      appBar: AppBar(),
      body: Loader<List<dynamic>>(
        load: _load,
        every: const Duration(seconds: 10),
        builder: (context, r, reload) {
          final k = Tokens.of(context);
          final d = asMap(r[0]);
          final snaps = asList(r[1]).map(asMap).toList();
          final incs = asList(r[2]).map(asMap).toList();
          final cmds = asList(r[3]);
          final s = asMap(d['status']);
          final procs = asList(s['top_processes']).map(asMap).toList();
          final progs = asList(s['programs']).map(asMap).toList();
          final paused = asList(s['suspended']).map(asMap).toList();
          final talkers = asList(s['top_network']).map(asMap).toList();
          Json? open;
          for (final i in incs) {
            if (i['status'] == 'open' || i['status'] == 'acknowledged') {
              open = i;
              break;
            }
          }
          final online = d['online'] != false;
          final h = health(
            state: d['state'] as String?,
            online: d['online'] as bool?,
            risk: d['risk'],
            programs: progs,
            incident: open,
            lastSeen: d['last_seen'],
          );
          final now = DateTime.now().millisecondsSinceEpoch / 1000;
          final t1 = online || snaps.isEmpty ? now : (asNum(snaps.last['ts']) ?? now);

          Future<void> act(Json p, [String? preset]) async {
            if (await showActionSheet(context, deviceId: id, proc: p, preset: preset)) await reload();
          }

          final risk = asNum(d['risk']);
          return ListView(
            padding: page,
            children: [
              PageHead('${d['name']}', trailing: ToneChip(h.chip, h.tone)),
              Card(
                margin: const EdgeInsets.only(bottom: 14),
                child: Padding(
                  padding: const EdgeInsets.all(16),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Row(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          ToneTile(iconFor(h.icon), tone: h.tone),
                          const SizedBox(width: 14),
                          Expanded(
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                Text(
                                  h.title,
                                  style: TextStyle(
                                    fontSize: 20,
                                    fontWeight: FontWeight.w700,
                                    letterSpacing: -.3,
                                    height: 1.25,
                                    color: k.text,
                                  ),
                                ),
                                const SizedBox(height: 3),
                                Text(h.text, style: muted(context, 14)),
                                if (open != null)
                                  Padding(
                                    padding: const EdgeInsets.only(top: 6),
                                    child: InkWell(
                                      borderRadius: BorderRadius.circular(6),
                                      onTap: () async {
                                        await Navigator.of(context).push(
                                          MaterialPageRoute(builder: (_) => IncidentScreen(open!['id'] as String)),
                                        );
                                        await reload();
                                      },
                                      child: Row(
                                        mainAxisSize: MainAxisSize.min,
                                        children: [
                                          Text(
                                            'See why',
                                            style: TextStyle(color: k.brand, fontWeight: FontWeight.w700, fontSize: 14),
                                          ),
                                          Icon(Icons.chevron_right_rounded, size: 18, color: k.brand),
                                        ],
                                      ),
                                    ),
                                  ),
                              ],
                            ),
                          ),
                        ],
                      ),
                      const SizedBox(height: 16),
                      Meters([
                        ('CPU', asNum(s['cpu_pct']), null),
                        ('Memory', asNum(s['mem_pct']), null),
                        ('Commit', asNum(s['commit_pct']), null),
                        ('Disk', asNum(s['disk_busy_pct']), null),
                        ('Slowdown risk', risk == null ? null : risk * 100, h.tone),
                      ]),
                      const SizedBox(height: 18),
                      if (snaps.length > 1)
                        LineChart(
                          t0: t1 - 3600,
                          t1: t1,
                          height: 150,
                          axis: online ? const ['1 h ago', '30 min ago', 'now'] : [hm(t1 - 3600), hm(t1 - 1800), hm(t1)],
                          label: 'CPU, memory and slowdown risk over the last hour',
                          series: [
                            ChartSeries('cpu_pct', 'CPU', k.cpu, snaps),
                            ChartSeries('mem_pct', 'Memory', k.memory, snaps),
                            ChartSeries('risk', 'Risk', k.risk, snaps, scale: 100),
                          ],
                        )
                      else
                        Text('The chart appears after a few heartbeats.', style: muted(context)),
                      const SizedBox(height: 16),
                      Container(
                        width: double.infinity,
                        padding: const EdgeInsets.only(top: 12),
                        decoration: BoxDecoration(border: Border(top: BorderSide(color: k.line))),
                        child: Text.rich(
                          TextSpan(
                            children: [
                              TextSpan(text: '${d['os'] ?? 'Windows'}  ·  ${d['hostname']}  ·  agent ${d['agent_version']}\n'),
                              if (online) ...[liveSpan(context), const TextSpan(text: ' · ')],
                              TextSpan(text: 'updated ${ago(d['last_seen'])}'),
                            ],
                          ),
                          style: muted(context),
                        ),
                      ),
                    ],
                  ),
                ),
              ),
              Section(
                title: 'Busiest programs',
                icon: Icons.insights_rounded,
                children: [
                  if (progs.isNotEmpty) ...[
                    for (var n = 0; n < progs.length; n++)
                      ProgramRow(progs[n], first: n == 0, onAct: () => act(progs[n])),
                    if (progs.any((g) => !canAct(g))) Note(adminNote, icon: Icons.lock_outline_rounded),
                    if (procs.isNotEmpty)
                      ExpansionTile(
                        title: Text(
                          'Individual processes',
                          style: TextStyle(fontSize: 14, fontWeight: FontWeight.w600, color: k.text),
                        ),
                        children: [
                          for (var n = 0; n < procs.length; n++)
                            ProcRow(procs[n], first: n == 0, onAct: () => act(procs[n])),
                        ],
                      ),
                  ] else if (procs.isEmpty)
                    Text('No data yet.', style: muted(context, 14))
                  else
                    for (var n = 0; n < procs.length; n++) ProcRow(procs[n], first: n == 0, onAct: () => act(procs[n])),
                ],
              ),
              if (paused.isNotEmpty)
                Section(
                  title: 'Paused by WinSight',
                  icon: Icons.pause_rounded,
                  subtitle: 'Resume them when the PC has recovered, or end them.',
                  children: [
                    for (var n = 0; n < paused.length; n++)
                      ProcRow(
                        paused[n],
                        first: n == 0,
                        below: Wrap(
                          spacing: 8,
                          children: [
                            OutlinedButton.icon(
                              onPressed: () => act(paused[n], 'resume'),
                              icon: const Icon(Icons.play_arrow_rounded, size: 20),
                              label: const Text('Resume'),
                            ),
                            TextButton(
                              onPressed: () => act(paused[n], 'terminate'),
                              style: TextButton.styleFrom(foregroundColor: k.tone(Tone.bad).$1),
                              child: const Text('End'),
                            ),
                          ],
                        ),
                      ),
                  ],
                ),
              if (s['net_sent_bps'] != null || s['net_recv_bps'] != null || talkers.isNotEmpty)
                Section(
                  title: 'Network',
                  icon: Icons.wifi_rounded,
                  children: [
                    StatGrid([
                      Stat('Upload', rate(s['net_sent_bps']), icon: Icons.north_rounded),
                      Stat('Download', rate(s['net_recv_bps']), icon: Icons.south_rounded),
                    ]),
                    if (talkers.isNotEmpty) ...[
                      const SizedBox(height: 4),
                      for (var n = 0; n < talkers.length; n++) _Talker(talkers[n], first: n == 0),
                      const Note('Only counts leave this PC, never the addresses themselves.', icon: Icons.shield_outlined),
                    ],
                  ],
                ),
              Section(
                title: 'Recent incidents',
                icon: Icons.notifications_none_rounded,
                children: [
                  if (incs.isEmpty) Text('None so far.', style: muted(context, 14)),
                  for (final i in incs.take(5)) IncidentTile(i, onChanged: reload),
                ],
              ),
              if (cmds.isNotEmpty)
                Section(
                  title: 'Remote actions',
                  icon: Icons.bolt_rounded,
                  children: [CommandList(cmds.take(6).toList())],
                ),
              Center(
                child: TextButton.icon(
                  style: TextButton.styleFrom(foregroundColor: k.tone(Tone.bad).$1),
                  icon: const Icon(Icons.delete_outline_rounded, size: 20),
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
          FilledButton(
            style: FilledButton.styleFrom(backgroundColor: Tokens.of(c).tone(Tone.bad).$3),
            onPressed: () => Navigator.pop(c, true),
            child: const Text('Remove'),
          ),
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

/// A program talking to the network: how many addresses a minute, and how fast.
class _Talker extends StatelessWidget {
  const _Talker(this.t, {this.first = false});
  final Json t;
  final bool first;

  @override
  Widget build(BuildContext context) {
    final k = Tokens.of(context);
    final half = (t['half_open'] as num?) ?? 0;
    return Container(
      decoration: BoxDecoration(border: first ? null : Border(top: BorderSide(color: k.line))),
      padding: const EdgeInsets.symmetric(vertical: 10),
      child: Row(
        children: [
          Avatar(t),
          const SizedBox(width: 12),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  progName(t),
                  style: TextStyle(fontWeight: FontWeight.w600, fontSize: 15, color: k.text),
                ),
                Text(
                  '${plural((t['remote_ips_60s'] as num?) ?? 0, 'address', 'addresses')} a minute'
                  '${half > 0 ? ' · $half unanswered' : ''}',
                  style: muted(context),
                ),
              ],
            ),
          ),
          const SizedBox(width: 8),
          Text(
            rate(t['net_bps']),
            style: TextStyle(fontWeight: FontWeight.w700, color: k.text),
          ),
        ],
      ),
    );
  }
}
