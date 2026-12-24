// One incident as a story, like the website: what happened, why WinSight thinks so (SHAP),
// what is involved, and what you can do.
import 'package:flutter/material.dart';

import '../api.dart';
import '../labels.dart';
import '../widgets.dart';
import 'action.dart';
import 'device.dart';

class IncidentScreen extends StatelessWidget {
  const IncidentScreen(this.id, {super.key});
  final String id;

  Future<(Json, Json?)> _load() async {
    final i = asMap(await Api.instance.get('/api/incidents/$id'));
    Json? device;
    try {
      device = asMap(await Api.instance.get('/api/devices/${i['device_id']}'));
    } catch (_) {
      // removed PC: the story still makes sense without its name
    }
    return (i, device);
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(),
      body: Loader<(Json, Json?)>(
        load: _load,
        every: const Duration(seconds: 15),
        builder: (context, data, reload) => _Story(data.$1, data.$2, reload),
      ),
    );
  }
}

class _Story extends StatelessWidget {
  const _Story(this.i, this.device, this.reload);
  final Json i;
  final Json? device;
  final Reload reload;

  @override
  Widget build(BuildContext context) {
    final k = Tokens.of(context);
    final ev = asMap(i['evidence']);
    final top = asMap(ev['top_process']);
    final group = asMap(ev['process_group']);
    final net = ev['network'] == null ? null : asMap(ev['network']);
    final explanation = asList(i['explanation']).map(asMap).toList();
    final reasons = asList(ev['warning_reasons']).map((r) => '$r').toList();
    final recs = asList(i['recommendations']).map((r) => '$r').toList();
    final commands = asList(i['commands']);
    final tabs = mainTabs(top);
    final unsure = i['uncertain'] == true && i['cause'] != 'normal';
    final others = asList(ev['candidates']).where((c) => c != i['cause']).toList();
    final canActTop = top['pid'] != null && canAct(top);
    final body = TextStyle(fontSize: 14.5, height: 1.45, color: k.text);
    const bold = TextStyle(fontWeight: FontWeight.w700);

    final lede = [
      'Started ${when(i['started_at'])}',
      if (i['status'] == 'interrupted')
        'the agent stopped while it was open (last check ${when(i['ended_at'])})'
      else if (i['ended_at'] is num && i['started_at'] is num)
        'lasted ${dur(i['started_at'] as num, i['ended_at'] as num)}'
      else
        'still going',
      if (i['confidence'] is num && i['cause'] != 'normal') '${pct01(i['confidence'])} confident',
    ].join(' · ');

    // 1. What happened
    final what = <Widget>[
      if ('${i['summary'] ?? ''}'.isNotEmpty)
        Padding(
          padding: const EdgeInsets.only(bottom: 12),
          child: Text('${i['summary']}', style: TextStyle(fontSize: 16, height: 1.5, color: k.text)),
        ),
      if (ev['time_to_impact_s'] is num) Callout('Expected impact in about ${dur(0, ev['time_to_impact_s'] as num)}'),
      if (reasons.isNotEmpty) Ticks(reasons),
      if (net != null) ..._networkFacts(context, net),
      if (unsure)
        Note(
          null,
          spans: [
            const TextSpan(text: 'Most likely '),
            TextSpan(text: causes[i['cause']] ?? '${i['cause']}', style: bold.copyWith(color: k.text)),
            if (others.isNotEmpty) ...[
              const TextSpan(text: ', but the evidence also fits '),
              TextSpan(text: others.map((c) => causes[c] ?? '$c').join(' or '), style: bold.copyWith(color: k.text)),
            ],
            const TextSpan(text: '. Treat it as a strong hint, not a verdict.'),
          ],
        ),
    ];

    // 3. What is involved
    final consumers = asList(asMap(ev['attribution'])['consumers']);
    final candidates = asList(net?['candidates']).map((c) => '$c').toList();
    final timeline = asList(ev['timeline']).map(asMap).toList();
    final involved = <Widget>[
      if (top['name'] != null) FocusRow(top),
      if (top['tree'] == true && top['children'] != null)
        Text.rich(
          TextSpan(
            children: [
              const TextSpan(text: 'It started '),
              TextSpan(text: plural(top['children'] as num, 'worker process', 'worker processes'), style: bold),
              const TextSpan(text: ' that produce the load; an action on it also applies to all of them.'),
            ],
          ),
          style: body,
        )
      else if (group['count'] != null)
        Text.rich(
          TextSpan(
            children: [
              TextSpan(text: '${group['count']} processes of '),
              TextSpan(text: '${group['display_name'] ?? group['name']}', style: bold),
              TextSpan(text: ' use ${pct(group['cpu_pct_total'])} CPU together.'),
            ],
          ),
          style: body,
        ),
      if (tabs.isNotEmpty)
        Padding(
          padding: const EdgeInsets.only(top: 6),
          child: Text.rich(
            TextSpan(
              children: [
                TextSpan(text: 'Browser tab${tabs.length > 1 ? 's' : ''} in this process: '),
                for (var n = 0; n < tabs.length; n++) ...[
                  if (n > 0) const TextSpan(text: ', '),
                  TextSpan(text: '${tabs[n]['site'] ?? 'new tab'}', style: bold),
                  if (tabs[n]['title'] != null) TextSpan(text: ' "${tabs[n]['title']}"'),
                  TextSpan(text: ' (${tabState(tabs[n])})', style: muted(context, 14)),
                ],
                const TextSpan(text: '.'),
              ],
            ),
            style: body,
          ),
        )
      else if (top['role'] == 'tab')
        Text(
          'This is one browser tab process (all tabs of one site share it). Ending it closes only those tabs.',
          style: muted(context, 13.5),
        ),
      if (i['cause'] == 'normal' && consumers.isNotEmpty) ..._attribution(context, asMap(ev['attribution'])),
      if (candidates.isNotEmpty)
        Padding(
          padding: const EdgeInsets.only(top: 6),
          child: Text.rich(
            TextSpan(
              children: [
                const TextSpan(
                  text: 'Windows does not say which program sent the data. Programs connected to other computers '
                      'all minute, most likely first: ',
                ),
                TextSpan(text: candidates.join(', '), style: bold),
                const TextSpan(text: '.'),
              ],
            ),
            style: body,
          ),
        ),
      if (timeline.length >= 2) _Timeline(timeline),
    ];

    // 4. What you can do
    final todo = <Widget>[
      if (recs.isNotEmpty) Ticks(recs, arrow: true),
      if (top['pid'] != null && !canAct(top)) Note('${top['note'] ?? adminNote}', icon: Icons.lock_outline_rounded),
      if (canActTop)
        Padding(
          padding: const EdgeInsets.only(top: 12),
          child: SizedBox(
            width: double.infinity,
            child: FilledButton.icon(
              icon: const Icon(Icons.bolt_rounded, size: 20),
              label: Text('Take action on ${progName(top)}...', overflow: TextOverflow.ellipsis),
              onPressed: () => _act(context, ev, top),
            ),
          ),
        ),
      if (i['status'] == 'open' || device != null)
        Padding(
          padding: const EdgeInsets.only(top: 10),
          child: Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              if (i['status'] == 'open')
                OutlinedButton.icon(
                  icon: const Icon(Icons.check_rounded, size: 20),
                  label: const Text('Acknowledge'),
                  onPressed: () async {
                    try {
                      await Api.instance.post('/api/incidents/${i['id']}/ack');
                      if (context.mounted) snack(context, 'Acknowledged. WinSight keeps watching.');
                      await reload();
                    } catch (e) {
                      if (context.mounted) snack(context, '$e');
                    }
                  },
                ),
              if (device != null)
                TextButton.icon(
                  icon: Icon(pcIcon(device!), size: 20),
                  label: Text('Open ${device!['name']}', overflow: TextOverflow.ellipsis),
                  onPressed: () => Navigator.of(context).push(
                    MaterialPageRoute(builder: (_) => DeviceScreen(device!['id'] as String)),
                  ),
                ),
            ],
          ),
        ),
      if (commands.isNotEmpty) Padding(padding: const EdgeInsets.only(top: 12), child: CommandList(commands)),
    ];

    var n = 0;
    final steps = <Widget>[
      Section(number: ++n, title: 'What happened', margin: EdgeInsets.zero, children: what),
      if (explanation.isNotEmpty)
        Section(
          number: ++n,
          title: 'Why WinSight thinks so',
          subtitle: 'How much each signal pushed the model towards this diagnosis (SHAP).',
          margin: EdgeInsets.zero,
          children: [ShapChart(explanation)],
        ),
      if (involved.isNotEmpty) Section(number: ++n, title: 'What is involved', margin: EdgeInsets.zero, children: involved),
      Section(
        number: ++n,
        title: 'What you can do',
        margin: EdgeInsets.zero,
        children: todo.isEmpty ? [Text('Nothing to do.', style: muted(context, 14))] : todo,
      ),
    ];

    return ListView(
      padding: page,
      children: [
        PageHead(
          causeText(i),
          eyebrow: Row(
            children: [
              Icon(kindIcon(i['kind']), size: 17, color: k.muted),
              const SizedBox(width: 6),
              Flexible(
                child: Text(
                  [kindText(i['kind'] as String?), if (device != null) '${device!['name']}'].join(' · '),
                  style: TextStyle(fontSize: 13, fontWeight: FontWeight.w600, color: k.muted),
                ),
              ),
            ],
          ),
          below: Wrap(
            spacing: 8,
            runSpacing: 6,
            children: [statusChip(i['status']), if (unsure) const ToneChip('Not certain', Tone.warn)],
          ),
          lede: lede,
        ),
        for (var s = 0; s < steps.length; s++) ...[
          if (s > 0)
            Align(
              alignment: Alignment.centerLeft,
              child: Container(width: 2, height: 14, margin: const EdgeInsets.only(left: 31), color: k.lineStrong),
            ),
          steps[s],
        ],
      ],
    );
  }

  Future<void> _act(BuildContext context, Json ev, Json top) async {
    // act on what the agent reports now, not on what this screen loaded minutes ago
    var ev2 = ev;
    try {
      ev2 = asMap(asMap(await Api.instance.get('/api/incidents/${i['id']}'))['evidence']);
    } catch (_) {}
    final top2 = asMap(ev2['top_process']);
    if (!context.mounted) return;
    if (top2['pid'] == null || !canAct(top2)) {
      snack(context, 'The incident has changed. Check the updated details.');
      await reload();
      return;
    }
    final sent = await showActionSheet(
      context,
      deviceId: i['device_id'] as String,
      proc: {...top2, 'group': asMap(ev2['process_group'])},
      incidentId: i['id'] as String,
    );
    if (sent || top2['pid'] != top['pid']) await reload();
  }

  List<Widget> _networkFacts(BuildContext context, Json n) {
    final reasons = asList(n['reasons']).map((r) => '$r').toList();
    final talkers = asList(n['talkers']).map(asMap).toList();
    final k = Tokens.of(context);
    return [
      if (reasons.isNotEmpty) Ticks(reasons),
      Padding(
        padding: const EdgeInsets.only(top: 8),
        child: StatGrid([
          Stat('Upload (1 min)', rate(n['up_bps']), icon: Icons.north_rounded),
          Stat('Download (1 min)', rate(n['down_bps']), icon: Icons.south_rounded),
          Stat('Addresses one program contacted', n['remote_ips'] is num ? '${(n['remote_ips'] as num).round()}' : '-'),
          Stat('Packets in per second', n['rx_pps'] is num ? fmtVal((n['rx_pps'] as num).round()) : '-'),
        ]),
      ),
      if (talkers.isNotEmpty)
        Padding(
          padding: const EdgeInsets.only(top: 10),
          child: Text.rich(
            TextSpan(
              children: [
                const TextSpan(text: 'Programs on the network: '),
                for (var t = 0; t < talkers.length; t++) ...[
                  if (t > 0) const TextSpan(text: ', '),
                  TextSpan(text: '${talkers[t]['name']}', style: const TextStyle(fontWeight: FontWeight.w700)),
                  TextSpan(
                    text: ' (${rate(talkers[t]['net_bps'])}, '
                        '${plural((talkers[t]['remote_ips_60s'] as num?) ?? 0, 'address', 'addresses')})',
                  ),
                ],
              ],
            ),
            style: TextStyle(fontSize: 13.5, height: 1.45, color: k.text),
          ),
        ),
      if (asList(n['kinds']).contains('flood'))
        const Note('The packets come from another device on the network, not from a program on this PC.'),
    ];
  }

  List<Widget> _attribution(BuildContext context, Json at) {
    final k = Tokens.of(context);
    final res = at['resource'];
    String amount(Json c) => res == 'memory'
        ? mem(c['private_mb'])
        : (res == 'disk' || res == 'network')
        ? '${((asNum(c['value']) ?? 0) / 1048576).toStringAsFixed(1)} MB/s'
        : 'CPU ${pct(c['cpu_pct'])}';
    final consumers = asList(at['consumers']).map(asMap).toList();
    return [
      Padding(
        padding: const EdgeInsets.only(top: 4),
        child: Text(
          'Where the load came from',
          style: TextStyle(fontWeight: FontWeight.w700, fontSize: 14.5, color: k.text),
        ),
      ),
      Padding(
        padding: const EdgeInsets.only(top: 2, bottom: 4),
        child: Text(
          'This does not match a fault type WinSight was trained on, so these are the programs that used most of '
          'the ${res == 'cpu' ? 'CPU' : res} in the last minute.',
          style: muted(context, 13.5),
        ),
      ),
      for (var n = 0; n < consumers.length; n++)
        Container(
          decoration: BoxDecoration(border: n == 0 ? null : Border(top: BorderSide(color: k.line))),
          padding: const EdgeInsets.symmetric(vertical: 10),
          child: Row(
            children: [
              Avatar(consumers[n]),
              const SizedBox(width: 12),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    ProgramName(consumers[n]),
                    Text(
                      [
                        if (consumers[n]['what'] != null) '${consumers[n]['what']}',
                        '${consumers[n]['name']}',
                        if (((consumers[n]['count'] as num?) ?? 1) > 1)
                          plural(consumers[n]['count'] as num, 'process', 'processes'),
                      ].join(' · '),
                      style: muted(context),
                    ),
                    if (asList(consumers[n]['services']).isNotEmpty)
                      Text('Windows services: ${asList(consumers[n]['services']).join(', ')}', style: muted(context)),
                    if (asMap(consumers[n]['tab'])['label'] != null)
                      Text.rich(
                        TextSpan(
                          children: [
                            const TextSpan(text: 'Mostly the browser tab '),
                            TextSpan(
                              text: '${asMap(consumers[n]['tab'])['label']}',
                              style: TextStyle(fontWeight: FontWeight.w700, color: k.text),
                            ),
                          ],
                        ),
                        style: muted(context),
                      ),
                  ],
                ),
              ),
              const SizedBox(width: 8),
              Text(
                amount(consumers[n]),
                style: TextStyle(fontWeight: FontWeight.w700, color: k.text),
              ),
            ],
          ),
        ),
    ];
  }
}

/// The checks the agent made while the incident was open: risk over time, then the exact values.
class _Timeline extends StatelessWidget {
  const _Timeline(this.tl);
  final List<Json> tl;

  @override
  Widget build(BuildContext context) {
    final k = Tokens.of(context);
    final t0 = asNum(tl.first['ts']) ?? 0, t1 = asNum(tl.last['ts']) ?? t0 + 1;
    final rows = tl.length > 12 ? tl.sublist(tl.length - 12) : tl;
    return Padding(
      padding: const EdgeInsets.only(top: 14),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Expanded(child: Text('Slowdown risk while it was open', style: muted(context, 12.5))),
              Text(plural(tl.length, 'check'), style: muted(context, 12.5)),
            ],
          ),
          const SizedBox(height: 8),
          LineChart(
            series: [ChartSeries('risk', 'Risk', k.risk, tl, scale: 100)],
            t0: t0,
            t1: t1,
            height: 90,
            axis: [hm(t0), hm(t1)],
            label: 'Slowdown risk at each check',
          ),
          ExpansionTile(
            title: Text(
              'Every check',
              style: TextStyle(fontSize: 14, fontWeight: FontWeight.w600, color: k.text),
            ),
            children: [
              for (final r in rows)
                Padding(
                  padding: const EdgeInsets.symmetric(vertical: 3),
                  child: Row(
                    children: [
                      SizedBox(width: 72, child: Text(clock(r['ts']), style: muted(context))),
                      SizedBox(width: 70, child: Text(states[r['state']] ?? '${r['state']}', style: TextStyle(fontSize: 13, color: k.text))),
                      SizedBox(
                        width: 40,
                        child: Text(pct01(r['risk']), textAlign: TextAlign.right, style: TextStyle(fontSize: 13, color: k.text)),
                      ),
                      const SizedBox(width: 12),
                      Expanded(
                        child: Text(
                          causes[r['cause']] ?? '${r['cause'] ?? '-'}',
                          overflow: TextOverflow.ellipsis,
                          style: muted(context),
                        ),
                      ),
                    ],
                  ),
                ),
            ],
          ),
        ],
      ),
    );
  }
}
