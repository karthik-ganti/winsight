// One incident: diagnosis, confidence, why the model thinks so (SHAP), evidence and actions.
import 'dart:math' as math;

import 'package:flutter/material.dart';

import '../api.dart';
import '../labels.dart';
import '../widgets.dart';
import 'action.dart';
import 'device.dart' show CommandList;

class IncidentScreen extends StatelessWidget {
  const IncidentScreen(this.id, {super.key});
  final String id;

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Incident')),
      body: Loader<Json>(
        load: () async => asMap(await Api.instance.get('/api/incidents/$id')),
        every: const Duration(seconds: 15),
        builder: (context, i, reload) => _IncidentBody(i, reload),
      ),
    );
  }
}

class _IncidentBody extends StatelessWidget {
  const _IncidentBody(this.i, this.reload);
  final Json i;
  final Reload reload;

  @override
  Widget build(BuildContext context) {
    final ev = asMap(i['evidence']);
    final top = asMap(ev['top_process']);
    final group = asMap(ev['process_group']);
    final explanation = asList(i['explanation']).map(asMap).toList();
    final others = asList(ev['candidates']).where((c) => c != i['cause']).toList();
    final reasons = asList(ev['warning_reasons']).map((r) => '$r').toList();
    final recs = asList(i['recommendations']).map((r) => '$r').toList();
    final commands = asList(i['commands']);
    final tabs = mainTabs(top);

    return ListView(
      padding: const EdgeInsets.only(bottom: 32),
      children: [
        Section(
          children: [
            Row(
              children: [
                Expanded(
                  child: Text(
                    kindText(i['kind'] as String?),
                    style: Theme.of(context).textTheme.titleLarge?.copyWith(fontWeight: FontWeight.w700),
                  ),
                ),
                Pill(i['status'] as String?),
              ],
            ),
            const SizedBox(height: 8),
            Text('${i['summary'] ?? ''}', style: const TextStyle(fontWeight: FontWeight.w600)),
            const SizedBox(height: 6),
            Text(
              'Started ${when(i['started_at'])}${i['ended_at'] != null ? ' · ended ${when(i['ended_at'])}' : ''}',
              style: muted(context),
            ),
            const SizedBox(height: 10),
            MetricGrid([
              Metric(causeText(i), i['cause'] == 'normal' ? 'Cause' : 'Likely cause'),
              Metric(pct01(i['confidence']), 'Confidence'),
              Metric(pct01(i['risk']), 'Slowdown risk'),
              Metric(
                i['cause'] == 'normal'
                    ? '-'
                    : i['uncertain'] == true
                    ? 'Not certain'
                    : 'Clear',
                'Diagnosis',
              ),
            ]),
            if (i['uncertain'] == true && i['cause'] != 'normal') ...[
              const SizedBox(height: 8),
              Text(
                'Most likely ${causes[i['cause']] ?? i['cause']}'
                '${others.isNotEmpty ? ', but the evidence also fits ${others.map((c) => causes[c] ?? c).join(' or ')}' : ''}. '
                'Treat it as a strong hint, not a verdict.',
                style: const TextStyle(fontSize: 13),
              ),
            ],
            if (i['status'] == 'open') ...[
              const SizedBox(height: 10),
              OutlinedButton.icon(
                icon: const Icon(Icons.check),
                label: const Text('Acknowledge'),
                onPressed: () async {
                  try {
                    await Api.instance.post('/api/incidents/${i['id']}/ack');
                    await reload();
                  } catch (e) {
                    if (context.mounted) snack(context, '$e');
                  }
                },
              ),
            ],
          ],
        ),
        if (reasons.isNotEmpty)
          Section(
            title: 'Why we warned',
            children: [
              if (ev['time_to_impact_s'] is num)
                Padding(
                  padding: const EdgeInsets.only(bottom: 6),
                  child: Text(
                    'Expected impact in about ${(ev['time_to_impact_s'] as num).round()} s',
                    style: const TextStyle(fontWeight: FontWeight.w700),
                  ),
                ),
              Bullets(reasons),
            ],
          ),
        if (ev['network'] != null) _NetworkEvidence(asMap(ev['network'])),
        if (i['cause'] == 'normal') _Attribution(asMap(ev['attribution'])),
        Section(
          title: 'Why the model thinks so',
          subtitle: 'Signals that pushed the diagnosis towards (red) or away from (green) this cause (SHAP).',
          children: explanation.isEmpty ? [const Text('No explanation available.')] : [_Shap(explanation)],
        ),
        Section(
          title: 'Evidence',
          children: [
            if (top['name'] != null)
              Text.rich(
                TextSpan(
                  children: [
                    const TextSpan(text: 'Most involved program: '),
                    TextSpan(
                      text: progName(top),
                      style: const TextStyle(fontWeight: FontWeight.w700),
                    ),
                    if (exeName(top).isNotEmpty) TextSpan(text: ' (${exeName(top)})', style: muted(context)),
                    if (about(top).isNotEmpty) TextSpan(text: ' · ${about(top)}', style: muted(context)),
                    if (top['role_label'] != null) TextSpan(text: ' · ${top['role_label']}', style: muted(context)),
                    if (top['tab_label'] != null) TextSpan(text: ': ${top['tab_label']}'),
                    TextSpan(
                      text: [
                        if (top['pid'] != null) ' (PID ${top['pid']})',
                        if (top['cpu_pct'] is num) ' - CPU ${pct(top['cpu_pct'])}',
                        if ((top['mem_growth_mb'] as num? ?? 0) != 0)
                          ' - memory +${(top['mem_growth_mb'] as num).round()} MB/min',
                        if ((top['handle_growth'] as num? ?? 0) != 0)
                          ' - handles +${(top['handle_growth'] as num).round()}/min',
                        if ((top['restarts'] as num? ?? 0) != 0) ' - ${top['restarts']} restarts',
                      ].join(),
                    ),
                  ],
                ),
              ),
            if (top['tree'] == true && top['children'] != null)
              Padding(
                padding: const EdgeInsets.only(top: 6),
                child: Text(
                  'It started ${top['children']} worker processes that produce the load; an action on it also '
                  'applies to all of them.',
                  style: const TextStyle(fontSize: 13),
                ),
              )
            else if (group['count'] != null)
              Padding(
                padding: const EdgeInsets.only(top: 6),
                child: Text(
                  '${group['count']} processes of ${group['display_name'] ?? group['name']} use '
                  '${pct(group['cpu_pct_total'])} CPU together.',
                  style: const TextStyle(fontSize: 13),
                ),
              ),
            if (top['pid'] != null && !canAct(top))
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: Row(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    LockChip(lockLabel(top)),
                    const SizedBox(width: 6),
                    Expanded(child: Text('${top['note'] ?? adminNote}', style: const TextStyle(fontSize: 13))),
                  ],
                ),
              ),
            if (tabs.isNotEmpty)
              Padding(
                padding: const EdgeInsets.only(top: 6),
                child: Text(
                  'Browser tab${tabs.length > 1 ? 's' : ''} in this process: '
                  '${tabs.map((t) => '${t['site'] ?? 'new tab'}${t['title'] != null ? ' "${t['title']}"' : ''} (${tabState(t)})').join(', ')}. '
                  'Close or discard ${tabs.length > 1 ? 'them' : 'it'} with Take action.',
                  style: const TextStyle(fontSize: 13),
                ),
              )
            else if (top['role'] == 'tab')
              Padding(
                padding: const EdgeInsets.only(top: 6),
                child: Text(
                  'This is one browser tab process (all tabs of one site share it). Ending it closes only those tabs.',
                  style: muted(context),
                ),
              ),
            if (top['name'] == null && group['count'] == null) Text('No process evidence.', style: muted(context)),
            _Timeline(asList(ev['timeline'])),
          ],
        ),
        if (recs.isNotEmpty || (top['pid'] != null && canAct(top)) || commands.isNotEmpty)
          Section(
            title: 'What you can do',
            children: [
              if (recs.isNotEmpty) Bullets(recs),
              if (top['pid'] != null && canAct(top)) ...[
                const SizedBox(height: 10),
                FilledButton.icon(
                  icon: const Icon(Icons.bolt),
                  label: Text('Take action on ${progName(top)}...', overflow: TextOverflow.ellipsis),
                  onPressed: () async {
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
                  },
                ),
              ],
              if (commands.isNotEmpty) ...[const SizedBox(height: 12), CommandList(commands)],
            ],
          ),
      ],
    );
  }
}

class _Shap extends StatelessWidget {
  const _Shap(this.factors);
  final List<Json> factors;

  @override
  Widget build(BuildContext context) {
    final maxAbs = factors.map((f) => (asNum(f['shap']) ?? 0).abs()).fold<double>(1e-9, math.max);
    final track = Theme.of(context).colorScheme.surfaceContainerHighest;
    return Column(
      children: [
        for (final f in factors)
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 5),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text.rich(
                  TextSpan(
                    children: [
                      TextSpan(text: '${f['label'] ?? f['feature']}'),
                      TextSpan(text: ' = ${_value(f['value'])}', style: muted(context)),
                    ],
                  ),
                ),
                const SizedBox(height: 4),
                LayoutBuilder(
                  builder: (context, box) {
                    final s = asNum(f['shap']) ?? 0;
                    final half = box.maxWidth / 2;
                    final w = s.abs() / maxAbs * half;
                    return Container(
                      height: 8,
                      decoration: BoxDecoration(color: track, borderRadius: BorderRadius.circular(4)),
                      child: Stack(
                        children: [
                          Positioned(
                            left: s >= 0 ? half : half - w,
                            width: w,
                            top: 0,
                            bottom: 0,
                            child: Container(
                              decoration: BoxDecoration(
                                color: s >= 0 ? const Color(0xFFC62F3A) : const Color(0xFF1B8A5A),
                                borderRadius: BorderRadius.circular(4),
                              ),
                            ),
                          ),
                        ],
                      ),
                    );
                  },
                ),
              ],
            ),
          ),
      ],
    );
  }

  static String _value(dynamic v) {
    if (v == null) return '-';
    if (v is num) return v == v.roundToDouble() ? '${v.round()}' : v.toStringAsFixed(2);
    return '$v';
  }
}

class _NetworkEvidence extends StatelessWidget {
  const _NetworkEvidence(this.n);
  final Json n;

  @override
  Widget build(BuildContext context) {
    final reasons = asList(n['reasons']).map((r) => '$r').toList();
    final talkers = asList(n['talkers']).map(asMap).toList();
    final candidates = asList(n['candidates']).map((c) => '$c').toList();
    return Section(
      title: 'Network activity',
      children: [
        if (reasons.isNotEmpty) Bullets(reasons),
        const SizedBox(height: 6),
        MetricGrid([
          Metric(rate(n['up_bps']), 'Upload (1 min)'),
          Metric(rate(n['down_bps']), 'Download (1 min)'),
          Metric(
            n['remote_ips'] is num ? '${(n['remote_ips'] as num).round()}' : '-',
            'Addresses one program contacted',
          ),
          Metric(n['rx_pps'] is num ? '${(n['rx_pps'] as num).round()}' : '-', 'Packets in /s'),
        ]),
        if (talkers.isNotEmpty)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: Text(
              'Programs on the network: ${talkers.map((t) => '${t['name']} (${rate(t['net_bps'])}, ${t['remote_ips_60s']} addresses)').join(', ')}',
              style: const TextStyle(fontSize: 13),
            ),
          ),
        if (candidates.isNotEmpty)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: Text(
              'Windows does not report which program sent the data (its per-program counter misses socket traffic '
              'and counts device I/O). Programs connected to other computers all minute, most likely first: '
              '${candidates.join(', ')}.',
              style: const TextStyle(fontSize: 13),
            ),
          ),
        if (asList(n['kinds']).contains('flood'))
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: Text(
              'The packets come from another device on the network, not from a program on this PC.',
              style: muted(context),
            ),
          ),
      ],
    );
  }
}

class _Attribution extends StatelessWidget {
  const _Attribution(this.at);
  final Json at;

  @override
  Widget build(BuildContext context) {
    final consumers = asList(at['consumers']).map(asMap).toList();
    if (consumers.isEmpty) return const SizedBox.shrink();
    final res = at['resource'];
    String amount(Json c) => res == 'memory'
        ? '${(asNum(c['private_mb']) ?? 0).round()} MB'
        : (res == 'disk' || res == 'network')
        ? '${((asNum(c['value']) ?? 0) / 1048576).toStringAsFixed(1)} MB/s'
        : 'CPU ${pct(c['cpu_pct'])}';
    return Section(
      title: 'Where the load came from',
      subtitle:
          'This does not match a fault type WinSight was trained on, so it shows the processes that used '
          'most of the ${res == 'cpu' ? 'CPU' : res} in the last minute.',
      children: [
        for (final c in consumers)
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 4),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text.rich(
                  TextSpan(
                    children: [
                      TextSpan(
                        text: progName(c),
                        style: const TextStyle(fontWeight: FontWeight.w700),
                      ),
                      if (exeName(c).isNotEmpty) TextSpan(text: ' (${exeName(c)})', style: muted(context)),
                      if (((c['count'] as num?) ?? 1) > 1) TextSpan(text: ' (${c['count']} processes)'),
                      TextSpan(text: ' - ${amount(c)}'),
                    ],
                  ),
                ),
                if (c['what'] != null) Text('${c['what']}', style: muted(context)),
                if (asList(c['services']).isNotEmpty)
                  Text('Windows services: ${asList(c['services']).join(', ')}', style: muted(context)),
                if (asMap(c['tab'])['label'] != null)
                  Text('Mostly the browser tab ${asMap(c['tab'])['label']}', style: const TextStyle(fontSize: 13)),
              ],
            ),
          ),
      ],
    );
  }
}

class _Timeline extends StatelessWidget {
  const _Timeline(this.tl);
  final List<dynamic> tl;

  @override
  Widget build(BuildContext context) {
    if (tl.isEmpty) return const SizedBox.shrink();
    final rows = tl.length > 12 ? tl.sublist(tl.length - 12) : tl;
    return ExpansionTile(
      tilePadding: EdgeInsets.zero,
      title: Text('Timeline (${tl.length} checks)', style: const TextStyle(fontSize: 14)),
      children: [
        for (final r in rows.map(asMap))
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 2),
            child: Row(
              children: [
                SizedBox(width: 70, child: Text(clock(r['ts']), style: muted(context))),
                SizedBox(width: 70, child: Text('${r['state']}')),
                SizedBox(width: 44, child: Text(pct01(r['risk']), textAlign: TextAlign.right)),
                const SizedBox(width: 10),
                Expanded(child: Text(causes[r['cause']] ?? '${r['cause'] ?? '-'}', overflow: TextOverflow.ellipsis)),
              ],
            ),
          ),
      ],
    );
  }
}
