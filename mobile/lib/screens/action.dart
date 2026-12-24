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
    useSafeArea: true,
    builder: (_) => _ActionSheet(deviceId: deviceId, proc: proc, incidentId: incidentId, preset: preset),
  );
  if (sent == true && context.mounted) snack(context, 'Sent. The PC picks it up within about 15 seconds.');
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
    final k = Tokens.of(context);
    final p = widget.proc;
    // Resume only for a program WinSight paused (the paused list opens this with resume or terminate).
    final keys = actions.keys.where(
      (key) =>
          (tabs.isNotEmpty || !tabActions.contains(key)) &&
          (key != 'resume' || widget.preset == 'resume' || widget.preset == 'terminate'),
    );
    return Padding(
      padding: EdgeInsets.fromLTRB(20, 0, 20, 16 + MediaQuery.of(context).viewInsets.bottom),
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
                  Text(
                    'Action on ${progName(p)}',
                    style: TextStyle(fontSize: 19, fontWeight: FontWeight.w700, color: k.text, letterSpacing: -.2),
                  ),
                  const SizedBox(height: 3),
                  Text(
                    pool
                        ? '${p['name']}, PID ${p['pid']}: the process that started the others'
                        : '${((p['count'] as num?) ?? 1) > 1 ? 'Busiest of its ${p['count']} processes: ' : ''}${p['name']}, PID ${p['pid']}',
                    style: muted(context, 13.5),
                  ),
                  const SizedBox(height: 14),
                  for (final key in keys)
                    _Choice(
                      label: actions[key]!.$1,
                      text: actions[key]!.$2,
                      selected: action == key,
                      risky: key == 'terminate',
                      onTap: () => setState(() => action = key),
                    ),
                  if (tabs.isNotEmpty) ...[
                    const SizedBox(height: 6),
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
                    Text('Ending the whole process closes every tab listed here.', style: muted(context)),
                  ],
                  if (pool && workers > 0)
                    Note(
                      'Applies to ${progName(p)} and all $workers of its worker processes, '
                      'so the whole program stops using the CPU.',
                      icon: Icons.account_tree_outlined,
                    ),
                  if (canTree)
                    CheckboxListTile(
                      value: tree,
                      onChanged: (v) => setState(() => tree = v ?? false),
                      title: Text(
                        'Also apply to its ${p['children'] != null ? '${p['children']} worker' : 'child'} processes',
                      ),
                      contentPadding: EdgeInsets.zero,
                      controlAffinity: ListTileControlAffinity.leading,
                    ),
                  const SizedBox(height: 12),
                  Text(
                    'The agent double-checks the request: protected system processes, other users\' processes and the '
                    'agent itself are always refused. Windows itself blocks changes to administrator programs. '
                    'Commands expire after 5 minutes.',
                    style: muted(context, 12.5),
                  ),
                ],
              ),
            ),
          ),
          const Divider(height: 24),
          CheckboxListTile(
            value: confirmed,
            onChanged: (v) => setState(() => confirmed = v ?? false),
            title: Text(
              'I understand this changes a running program on my PC.',
              style: TextStyle(fontSize: 14.5, fontWeight: FontWeight.w600, color: k.text),
            ),
            contentPadding: EdgeInsets.zero,
            visualDensity: VisualDensity.compact,
            controlAffinity: ListTileControlAffinity.leading,
          ),
          const SizedBox(height: 4),
          Row(
            mainAxisAlignment: MainAxisAlignment.end,
            children: [
              TextButton(onPressed: () => Navigator.of(context).pop(false), child: const Text('Cancel')),
              const SizedBox(width: 8),
              FilledButton(
                style: FilledButton.styleFrom(
                  backgroundColor: k.tone(Tone.bad).$3,
                  foregroundColor: Colors.white,
                  padding: const EdgeInsets.symmetric(horizontal: 26),
                ),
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

/// One choice of the action sheet: what it says, what it does; the risky one turns red when chosen.
class _Choice extends StatelessWidget {
  const _Choice({required this.label, required this.text, required this.selected, required this.risky, required this.onTap});
  final String label, text;
  final bool selected, risky;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final k = Tokens.of(context);
    final (_, badSoft, badDot) = k.tone(Tone.bad);
    final accent = risky ? badDot : k.brand;
    return Padding(
      padding: const EdgeInsets.only(bottom: 8),
      child: Semantics(
        inMutuallyExclusiveGroup: true,
        checked: selected,
        button: true,
        child: Material(
          color: selected ? (risky ? badSoft : k.brandSoft) : k.card,
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(12),
            side: BorderSide(color: selected ? accent : k.line, width: selected ? 1.5 : 1),
          ),
          child: InkWell(
            borderRadius: BorderRadius.circular(12),
            onTap: onTap,
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: 13, vertical: 11),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Icon(
                    selected ? Icons.radio_button_checked : Icons.radio_button_unchecked,
                    size: 20,
                    color: selected ? accent : k.faint,
                  ),
                  const SizedBox(width: 12),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          label,
                          style: TextStyle(fontWeight: FontWeight.w600, fontSize: 14.5, color: k.text),
                        ),
                        const SizedBox(height: 1),
                        Text(text, style: muted(context, 12.5)),
                      ],
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}
