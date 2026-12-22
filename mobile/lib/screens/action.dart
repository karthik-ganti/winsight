// Remote action on a process (or one of its browser tabs). The server signs the command;
// the agent re-checks it (protected processes, other users, PID reuse) before acting.
import 'package:flutter/material.dart';

import '../api.dart';
import '../labels.dart';
import '../widgets.dart';

/// Tabs the WinSight browser extension found in a process (main frames only: those can be closed).
List<Json> mainTabs(Json p) =>
    asList(p['tabs']).map(asMap).where((t) => t['frame'] != 'embedded' && t['tab_id'] != null).toList();

String tabState(Json t) =>
    '${t['focused'] == true
        ? 'in front'
        : t['visible'] == true
        ? 'visible'
        : 'hidden'}${t['audible'] == true ? ', playing audio' : ''}';

/// Returns true when a command was sent.
Future<bool> showActionSheet(
  BuildContext context, {
  required String deviceId,
  required Json proc,
  String? incidentId,
  String? preset,
}) async {
  final sent = await showModalBottomSheet<bool>(
    context: context,
    isScrollControlled: true,
    showDragHandle: true,
    builder: (_) => _ActionSheet(deviceId: deviceId, proc: proc, incidentId: incidentId, preset: preset),
  );
  if (sent == true && context.mounted) snack(context, 'Sent. The agent picks it up within about 15 s.');
  return sent == true;
}

class _ActionSheet extends StatefulWidget {
  const _ActionSheet({required this.deviceId, required this.proc, this.incidentId, this.preset});
  final String deviceId;
  final Json proc;
  final String? incidentId;
  final String? preset;
  @override
  State<_ActionSheet> createState() => _ActionSheetState();
}

class _ActionSheetState extends State<_ActionSheet> {
  late final List<Json> tabs = mainTabs(widget.proc);
  late String action = widget.preset ?? (tabs.isNotEmpty ? 'close_tab' : 'suspend');
  int tab = 0;
  /// A worker pool (python.exe that started 42 python.exe workers): the action always covers the
  /// whole program. Pausing only the parent would leave the load running and the program stuck.
  bool get pool => widget.proc['tree'] == true;
  late bool tree = pool;
  bool confirmed = false;
  bool busy = false;

  bool get canTree => !pool && ((asMap(widget.proc['group'])['count'] as num?) ?? 0) > 1;

  int get workers {
    final p = widget.proc;
    return ((p['children'] as num?) ?? (((p['count'] as num?) ?? 1) - 1)).toInt();
  }

  Future<void> _send() async {
    setState(() => busy = true);
    final p = widget.proc;
    final isTab = tabActions.contains(action);
    try {
      await Api.instance.post('/api/devices/${widget.deviceId}/commands', {
        'action': action,
        'pid': p['pid'],
        'process_name': p['name'],
        'create_time': p['create_time'],
        'tree': pool || tree,
        'incident_id': widget.incidentId,
        'confirm': confirmed,
        if (isTab && tabs.isNotEmpty) ...{'tab_id': tabs[tab]['tab_id'], 'site': tabs[tab]['site']},
      });
      if (mounted) Navigator.of(context).pop(true);
    } catch (e) {
      if (mounted) {
        setState(() => busy = false);
        snack(context, '$e');
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final p = widget.proc;
    final choices = actions.entries.where((e) => tabs.isNotEmpty || !tabActions.contains(e.key));
    return Padding(
      padding: EdgeInsets.fromLTRB(16, 0, 16, 16 + MediaQuery.of(context).viewInsets.bottom),
      // The choices scroll; the confirmation and Send stay pinned at the bottom (small phones).
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        mainAxisSize: MainAxisSize.min,
        children: [
          Flexible(
            child: SingleChildScrollView(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                mainAxisSize: MainAxisSize.min,
                children: [
                  Text('Action on ${progName(p)}', style: Theme.of(context).textTheme.titleMedium),
                  Text(
                    pool
                        ? '${p['name']}, PID ${p['pid']}: the process that started the others'
                        : '${((p['count'] as num?) ?? 1) > 1 ? 'Busiest of its ${p['count']} processes: ' : ''}${p['name']}, PID ${p['pid']}',
                    style: muted(context),
                  ),
                  const SizedBox(height: 8),
                  for (final e in choices)
                    RadioListTile<String>(
                      value: e.key,
                      groupValue: action,
                      onChanged: (v) => setState(() => action = v ?? action),
                      title: Text(e.value),
                      dense: true,
                      contentPadding: EdgeInsets.zero,
                    ),
                  if (tabs.isNotEmpty) ...[
                    DropdownButtonFormField<int>(
                      value: tab,
                      isExpanded: true,
                      decoration: const InputDecoration(labelText: 'Tab'),
                      items: [
                        for (var n = 0; n < tabs.length; n++)
                          DropdownMenuItem(
                            value: n,
                            child: Text(
                              '${tabs[n]['site'] ?? 'new tab'} (${tabState(tabs[n])})',
                              overflow: TextOverflow.ellipsis,
                            ),
                          ),
                      ],
                      onChanged: (v) => setState(() => tab = v ?? 0),
                    ),
                    const SizedBox(height: 6),
                    Text(
                      'Closing or discarding a tab leaves the rest of the browser running. Ending the process closes '
                      'every tab listed here.',
                      style: muted(context),
                    ),
                  ],
                  if (pool && workers > 0)
                    Padding(
                      padding: const EdgeInsets.symmetric(vertical: 6),
                      child: Row(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          const Icon(Icons.account_tree_outlined, size: 18),
                          const SizedBox(width: 8),
                          Expanded(
                            child: Text(
                              'Applies to ${progName(p)} and all $workers of its worker processes, '
                              'so the whole program stops using the CPU.',
                            ),
                          ),
                        ],
                      ),
                    ),
                  if (canTree)
                    CheckboxListTile(
                      value: tree,
                      onChanged: (v) => setState(() => tree = v ?? false),
                      title: Text('Also apply to its ${p['children'] != null ? '${p['children']} worker' : 'child'} processes'),
                      contentPadding: EdgeInsets.zero,
                      controlAffinity: ListTileControlAffinity.leading,
                    ),
                  const SizedBox(height: 6),
                  Text(
                    'The agent double-checks the request: protected system processes, other users\' processes and the '
                    'agent itself are always refused. WinSight runs without administrator rights, so Windows itself '
                    'blocks changes to administrator programs. Commands expire after 5 minutes.',
                    style: muted(context),
                  ),
                ],
              ),
            ),
          ),
          const Divider(),
          CheckboxListTile(
            value: confirmed,
            onChanged: (v) => setState(() => confirmed = v ?? false),
            title: const Text('I understand this changes a running program on my PC.'),
            contentPadding: EdgeInsets.zero,
            controlAffinity: ListTileControlAffinity.leading,
          ),
          Row(
            mainAxisAlignment: MainAxisAlignment.end,
            children: [
              TextButton(onPressed: () => Navigator.of(context).pop(false), child: const Text('Cancel')),
              const SizedBox(width: 8),
              FilledButton(
                style: FilledButton.styleFrom(backgroundColor: const Color(0xFFC62F3A)),
                onPressed: confirmed && !busy ? _send : null,
                child: const Text('Send'),
              ),
            ],
          ),
        ],
      ),
    );
  }
}
