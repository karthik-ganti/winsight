// Building blocks shared by the screens. They are the same pieces as the website's (web/ui.js and
// web/style.css), so the phone app, the website and the PC app look and read alike.
import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/material.dart';

import 'api.dart';
import 'labels.dart';
import 'theme.dart';

export 'theme.dart';

/// Padding of every page.
const page = EdgeInsets.fromLTRB(16, 4, 16, 28);

/// Open incidents, for the badge on the Incidents tab (set by the screens that load them).
final openIncidents = ValueNotifier<int>(0);

/// The icons behind the names labels.dart uses (the same names as the website's icon set).
const _icons = <String, IconData>{
  'trend': Icons.trending_up_rounded,
  'gauge': Icons.speed_rounded,
  'memory': Icons.memory_rounded,
  'alert': Icons.warning_amber_rounded,
  'shield': Icons.shield_outlined,
  'wifi': Icons.wifi_rounded,
  'unplug': Icons.power_off_outlined,
  'check': Icons.check_rounded,
};

IconData iconFor(String name) => _icons[name] ?? Icons.warning_amber_rounded;
IconData kindIcon(dynamic kind) => iconFor(kindIcons[kind] ?? 'alert');

/// A laptop or a desktop PC, going by its name (the agent does not report the case type).
IconData pcIcon(Json d) => RegExp('lap|book|note', caseSensitive: false).hasMatch('${d['name']} ${d['hostname']}')
    ? Icons.laptop_rounded
    : Icons.desktop_windows_rounded;

Tone statusTone(dynamic s) => switch (s) {
  'open' => Tone.bad,
  'acknowledged' => Tone.warn,
  'resolved' => Tone.ok,
  _ => Tone.off,
};

TextStyle muted(BuildContext context, [double size = 13]) =>
    TextStyle(fontSize: size, color: Tokens.of(context).muted, height: 1.4);

double _clamp(double v, double lo, double hi) => v < lo ? lo : (v > hi ? hi : v);

// ------------------------------------------------------------------ small pieces --

/// A status pill: a coloured dot and a word ("Healthy", "Open"). tone null: the brand colour, no dot.
class ToneChip extends StatelessWidget {
  const ToneChip(this.text, this.tone, {super.key});
  final String text;
  final Tone? tone;

  @override
  Widget build(BuildContext context) {
    final k = Tokens.of(context);
    final (fg, bg, dot) = tone == null ? (k.brand, k.brandSoft, k.brand) : k.tone(tone!);
    return Container(
      height: 26,
      padding: const EdgeInsets.symmetric(horizontal: 10),
      decoration: BoxDecoration(color: bg, borderRadius: BorderRadius.circular(99)),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          if (tone != null) ...[
            Container(
              width: 7,
              height: 7,
              decoration: BoxDecoration(color: dot, shape: BoxShape.circle),
            ),
            const SizedBox(width: 6),
          ],
          Text(
            text,
            style: TextStyle(color: fg, fontSize: 12.5, fontWeight: FontWeight.w600),
          ),
        ],
      ),
    );
  }
}

Widget statusChip(dynamic status) => ToneChip(statusText(status as String?), statusTone(status));

/// A rounded square with an icon, tinted by tone (or the brand colour).
class ToneTile extends StatelessWidget {
  const ToneTile(this.icon, {super.key, this.tone, this.brand = false, this.size = 44, this.background});
  final IconData icon;
  final Tone? tone;
  final bool brand;
  final double size;
  final Color? background;

  @override
  Widget build(BuildContext context) {
    final k = Tokens.of(context);
    final (fg, bg, _) = brand ? (k.brand, k.brandSoft, k.brand) : k.tone(tone ?? Tone.off);
    return Container(
      width: size,
      height: size,
      decoration: BoxDecoration(color: background ?? bg, borderRadius: BorderRadius.circular(size * .3)),
      child: Icon(icon, color: fg, size: size * .52),
    );
  }
}

/// A round number for the steps of an incident's story.
class NumberDot extends StatelessWidget {
  const NumberDot(this.n, {super.key});
  final int n;

  @override
  Widget build(BuildContext context) {
    final k = Tokens.of(context);
    return Container(
      width: 28,
      height: 28,
      alignment: Alignment.center,
      decoration: BoxDecoration(color: k.brandSoft, shape: BoxShape.circle),
      child: Text(
        '$n',
        style: TextStyle(color: k.brand, fontSize: 13, fontWeight: FontWeight.w700),
      ),
    );
  }
}

/// A green dot and "Live", as a text span (so it wraps with the text after it).
InlineSpan liveSpan(BuildContext context) {
  final (fg, _, dot) = Tokens.of(context).tone(Tone.ok);
  return TextSpan(
    children: [
      WidgetSpan(
        alignment: PlaceholderAlignment.middle,
        child: Container(
          width: 8,
          height: 8,
          margin: const EdgeInsets.only(right: 6),
          decoration: BoxDecoration(color: dot, shape: BoxShape.circle),
        ),
      ),
      TextSpan(
        text: 'Live',
        style: TextStyle(color: fg, fontWeight: FontWeight.w600),
      ),
    ],
  );
}

/// A horizontal bar on a soft track; fraction 0..1.
class Bar extends StatelessWidget {
  const Bar(this.fraction, {super.key, required this.color, this.height = 8});
  final double fraction;
  final Color color;
  final double height;

  @override
  Widget build(BuildContext context) {
    final k = Tokens.of(context);
    return Container(
      height: height,
      alignment: Alignment.centerLeft,
      decoration: BoxDecoration(color: k.sunken, borderRadius: BorderRadius.circular(99)),
      child: FractionallySizedBox(
        widthFactor: _clamp(fraction, 0, 1),
        heightFactor: 1,
        child: DecoratedBox(
          decoration: BoxDecoration(color: color, borderRadius: BorderRadius.circular(99)),
        ),
      ),
    );
  }
}

typedef MeterItem = (String label, num? value, Tone? tone);

/// Bars for CPU, memory, disk... A bar turns amber from 85% and red from 95%, unless a tone is given.
class Meters extends StatelessWidget {
  const Meters(this.items, {super.key, this.compact = false});
  final List<MeterItem> items;
  final bool compact;

  @override
  Widget build(BuildContext context) {
    final k = Tokens.of(context);
    final size = compact ? 13.0 : 14.0;
    return Column(
      children: [
        for (final (label, v, tone) in items)
          Padding(
            padding: EdgeInsets.symmetric(vertical: compact ? 4 : 5.5),
            child: Semantics(
              label: '$label ${pct(v)}',
              excludeSemantics: true,
              child: Row(
                children: [
                  SizedBox(
                    width: compact ? 62 : 108,
                    child: Text(label, style: TextStyle(color: k.muted, fontSize: size)),
                  ),
                  Expanded(
                    child: Bar(
                      v == null ? 0 : math.max(v > 0 ? .015 : 0.0, v.toDouble() / 100),
                      height: compact ? 6 : 8,
                      color: tone != null
                          ? k.tone(tone).$3
                          : (v ?? 0) >= 95
                          ? k.tone(Tone.bad).$3
                          : (v ?? 0) >= 85
                          ? k.tone(Tone.warn).$3
                          : k.brand,
                    ),
                  ),
                  SizedBox(
                    width: compact ? 44 : 52,
                    child: Text(
                      pct(v),
                      textAlign: TextAlign.right,
                      style: TextStyle(
                        fontSize: size,
                        fontWeight: FontWeight.w700,
                        color: k.text,
                        fontFeatures: const [FontFeature.tabularFigures()],
                      ),
                    ),
                  ),
                ],
              ),
            ),
          ),
      ],
    );
  }
}

/// A number on a soft tile: "Upload  3.0 MB/s".
class Stat extends StatelessWidget {
  const Stat(this.label, this.value, {super.key, this.icon});
  final String label, value;
  final IconData? icon;

  @override
  Widget build(BuildContext context) {
    final k = Tokens.of(context);
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
      decoration: BoxDecoration(color: k.sunken, borderRadius: BorderRadius.circular(12)),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              if (icon != null) ...[
                Padding(
                  padding: const EdgeInsets.only(top: 1),
                  child: Icon(icon, size: 15, color: k.muted),
                ),
                const SizedBox(width: 6),
              ],
              Flexible(child: Text(label, style: muted(context, 12.5))),
            ],
          ),
          const SizedBox(height: 2),
          Text(
            value,
            style: TextStyle(fontSize: 18, fontWeight: FontWeight.w700, color: k.text),
          ),
        ],
      ),
    );
  }
}

/// Stats two by two, each pair as tall as its taller tile.
class StatGrid extends StatelessWidget {
  const StatGrid(this.stats, {super.key});
  final List<Stat> stats;

  @override
  Widget build(BuildContext context) => Column(
    children: [
      for (var n = 0; n < stats.length; n += 2)
        Padding(
          padding: EdgeInsets.only(top: n == 0 ? 0 : 10),
          child: IntrinsicHeight(
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Expanded(child: stats[n]),
                const SizedBox(width: 10),
                Expanded(child: n + 1 < stats.length ? stats[n + 1] : const SizedBox()),
              ],
            ),
          ),
        ),
    ],
  );
}

// --------------------------------------------------------------- page and cards --

/// The top of a page: a big title, an optional line under it, and an action on the right.
class PageHead extends StatelessWidget {
  const PageHead(this.title, {super.key, this.lede, this.trailing, this.eyebrow, this.below});
  final String title;
  final String? lede;
  final Widget? trailing, eyebrow, below;

  @override
  Widget build(BuildContext context) {
    final k = Tokens.of(context);
    return Padding(
      padding: const EdgeInsets.fromLTRB(2, 6, 2, 18),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (eyebrow != null) Padding(padding: const EdgeInsets.only(bottom: 6), child: eyebrow),
          Row(
            children: [
              Expanded(
                child: Text(
                  title,
                  style: TextStyle(
                    fontSize: title.length > 34 ? 22 : 27,
                    height: 1.2,
                    fontWeight: FontWeight.w700,
                    letterSpacing: -.5,
                    color: k.text,
                  ),
                ),
              ),
              if (trailing != null) ...[const SizedBox(width: 12), trailing!],
            ],
          ),
          if (below != null) Padding(padding: const EdgeInsets.only(top: 10), child: below),
          if (lede != null)
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: Text(lede!, style: muted(context, 15)),
            ),
        ],
      ),
    );
  }
}

/// A white card with a heading (an icon or a step number, a title, something on the right).
class Section extends StatelessWidget {
  const Section({
    super.key,
    this.title,
    this.icon,
    this.number,
    this.trailing,
    this.subtitle,
    required this.children,
    this.margin = const EdgeInsets.only(bottom: 14),
  });
  final String? title, subtitle;
  final IconData? icon;
  final int? number;
  final Widget? trailing;
  final List<Widget> children;
  final EdgeInsets margin;

  @override
  Widget build(BuildContext context) {
    final k = Tokens.of(context);
    return Card(
      margin: margin,
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            if (title != null)
              Row(
                children: [
                  if (number != null) ...[NumberDot(number!), const SizedBox(width: 10)],
                  if (number == null && icon != null) ...[Icon(icon, size: 20, color: k.muted), const SizedBox(width: 9)],
                  Expanded(
                    child: Text(
                      title!,
                      style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700, color: k.text, letterSpacing: -.1),
                    ),
                  ),
                  if (trailing != null) trailing!,
                ],
              ),
            if (subtitle != null)
              Padding(
                padding: EdgeInsets.only(top: title == null ? 0 : 8),
                child: Text(subtitle!, style: muted(context, 13.5)),
              ),
            if (title != null || subtitle != null) const SizedBox(height: 12),
            ...children,
          ],
        ),
      ),
    );
  }
}

/// A grey box with an icon and a short explanation.
class Note extends StatelessWidget {
  const Note(this.text, {super.key, this.icon = Icons.info_outline_rounded, this.spans, this.top = 10});
  final String? text;
  final List<InlineSpan>? spans;
  final IconData icon;
  final double top;

  @override
  Widget build(BuildContext context) {
    final k = Tokens.of(context);
    final style = TextStyle(fontSize: 13.5, height: 1.45, color: k.muted);
    return Container(
      width: double.infinity,
      margin: EdgeInsets.only(top: top),
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 11),
      decoration: BoxDecoration(color: k.sunken, borderRadius: BorderRadius.circular(12)),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Padding(
            padding: const EdgeInsets.only(top: 1),
            child: Icon(icon, size: 18, color: k.muted),
          ),
          const SizedBox(width: 10),
          Expanded(child: spans == null ? Text(text!, style: style) : Text.rich(TextSpan(children: spans), style: style)),
        ],
      ),
    );
  }
}

/// An amber line for what needs attention soon ("Expected impact in about 40 s").
class Callout extends StatelessWidget {
  const Callout(this.text, {super.key, this.icon = Icons.schedule_rounded});
  final String text;
  final IconData icon;

  @override
  Widget build(BuildContext context) {
    final (fg, bg, _) = Tokens.of(context).tone(Tone.warn);
    return Container(
      width: double.infinity,
      margin: const EdgeInsets.only(bottom: 12),
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 11),
      decoration: BoxDecoration(color: bg, borderRadius: BorderRadius.circular(12)),
      child: Row(
        children: [
          Icon(icon, size: 19, color: fg),
          const SizedBox(width: 10),
          Expanded(
            child: Text(
              text,
              style: TextStyle(color: fg, fontWeight: FontWeight.w600, fontSize: 14),
            ),
          ),
        ],
      ),
    );
  }
}

/// A list with a small mark before each line (a dot for facts, an arrow for advice).
class Ticks extends StatelessWidget {
  const Ticks(this.items, {super.key, this.arrow = false});
  final List<String> items;
  final bool arrow;

  @override
  Widget build(BuildContext context) {
    final k = Tokens.of(context);
    return Padding(
      padding: const EdgeInsets.only(bottom: 4),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          for (final s in items)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 4),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  SizedBox(
                    width: 18,
                    height: 20,
                    child: Center(
                      child: arrow
                          ? Icon(Icons.arrow_forward_rounded, size: 17, color: k.brand)
                          : Icon(Icons.fiber_manual_record, size: 8, color: k.brand),
                    ),
                  ),
                  const SizedBox(width: 10),
                  Expanded(
                    child: Text(
                      capitalise(s),
                      style: TextStyle(fontSize: 14.5, height: 1.4, color: k.text),
                    ),
                  ),
                ],
              ),
            ),
        ],
      ),
    );
  }
}

/// An empty list: a tile, a title, a sentence and maybe a button.
class EmptyState extends StatelessWidget {
  const EmptyState(this.icon, this.title, {super.key, this.text, this.action});
  final IconData icon;
  final String title;
  final String? text;
  final Widget? action;

  @override
  Widget build(BuildContext context) {
    final k = Tokens.of(context);
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 30, horizontal: 16),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          ToneTile(icon, brand: true, size: 54),
          const SizedBox(height: 12),
          Text(
            title,
            textAlign: TextAlign.center,
            style: TextStyle(fontWeight: FontWeight.w700, fontSize: 16, color: k.text),
          ),
          if (text != null)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text(text!, textAlign: TextAlign.center, style: muted(context, 14)),
            ),
          if (action != null) Padding(padding: const EdgeInsets.only(top: 16), child: action),
        ],
      ),
    );
  }
}

/// A segmented filter: [All | Open | Resolved].
class Seg<T> extends StatelessWidget {
  const Seg({super.key, required this.options, required this.value, required this.onChanged});
  final List<(T, String)> options;
  final T value;
  final ValueChanged<T> onChanged;

  @override
  Widget build(BuildContext context) {
    final k = Tokens.of(context);
    return Container(
      padding: const EdgeInsets.all(3),
      decoration: BoxDecoration(color: k.sunken, borderRadius: BorderRadius.circular(11)),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          for (final (v, label) in options)
            Semantics(
              button: true,
              selected: v == value,
              child: GestureDetector(
                behavior: HitTestBehavior.opaque,
                onTap: () => onChanged(v),
                child: Container(
                  height: 32,
                  padding: const EdgeInsets.symmetric(horizontal: 14),
                  alignment: Alignment.center,
                  decoration: v == value
                      ? BoxDecoration(
                          color: k.card,
                          borderRadius: BorderRadius.circular(8),
                          border: Border.all(color: k.line),
                          boxShadow: const [BoxShadow(color: Color(0x14101828), blurRadius: 3, offset: Offset(0, 1))],
                        )
                      : null,
                  child: Text(
                    label,
                    style: TextStyle(
                      fontWeight: FontWeight.w600,
                      fontSize: 13.5,
                      color: v == value ? k.text : k.muted,
                    ),
                  ),
                ),
              ),
            ),
        ],
      ),
    );
  }
}

/// A small grey label for dates in a list ("Today", "Yesterday", "21 Dec").
class GroupLabel extends StatelessWidget {
  const GroupLabel(this.text, {super.key, this.first = false});
  final String text;
  final bool first;

  @override
  Widget build(BuildContext context) => Padding(
    padding: EdgeInsets.only(top: first ? 0 : 14, bottom: 2),
    child: Text(
      text,
      style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.w700, color: Tokens.of(context).muted),
    ),
  );
}

// ---------------------------------------------------------------------- programs --

/// The first letter of a program, or a globe for browsers and the Windows logo for Windows.
class Avatar extends StatelessWidget {
  const Avatar(this.p, {super.key, this.onSunken = false});
  final Json p;
  final bool onSunken;

  @override
  Widget build(BuildContext context) {
    final k = Tokens.of(context);
    final letter = RegExp('[A-Za-z0-9]').firstMatch(progName(p))?.group(0)?.toUpperCase() ?? '?';
    final Widget glyph = switch (p['category']) {
      'browser' => Icon(Icons.public, size: 19, color: k.muted),
      'windows' => Icon(Icons.window, size: 19, color: k.muted),
      _ => Text(
        letter,
        style: TextStyle(fontWeight: FontWeight.w700, fontSize: 15, color: k.muted),
      ),
    };
    return ExcludeSemantics(
      child: Container(
        width: 38,
        height: 38,
        alignment: Alignment.center,
        decoration: BoxDecoration(color: onSunken ? k.card : k.sunken, borderRadius: BorderRadius.circular(11)),
        child: glyph,
      ),
    );
  }
}

/// "Windows" / "Admin only" badge for programs WinSight may not change; tap for the reason.
class LockChip extends StatelessWidget {
  const LockChip(this.label, {super.key, this.note, this.onSunken = false});
  final String label;
  final String? note;
  final bool onSunken;

  @override
  Widget build(BuildContext context) {
    final k = Tokens.of(context);
    final chip = Container(
      height: 21,
      padding: const EdgeInsets.symmetric(horizontal: 7),
      decoration: BoxDecoration(color: onSunken ? k.card : k.sunken, borderRadius: BorderRadius.circular(6)),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Icon(Icons.lock_outline_rounded, size: 12, color: k.muted),
          const SizedBox(width: 4),
          Text(
            label,
            style: TextStyle(fontSize: 11.5, fontWeight: FontWeight.w600, color: k.muted),
          ),
        ],
      ),
    );
    if (note == null) return chip;
    return InkWell(
      borderRadius: BorderRadius.circular(6),
      onTap: () => showDialog<void>(
        context: context,
        builder: (c) => AlertDialog(
          title: Text(label == 'Windows' ? 'Part of Windows' : 'Needs administrator rights'),
          content: Text(note!),
          actions: [TextButton(onPressed: () => Navigator.pop(c), child: const Text('OK'))],
        ),
      ),
      child: chip,
    );
  }
}

/// " · Chrome tab: www.youtube.com (hidden tab)" for browser sub-processes, else ''.
String roleText(Json p) => p['role_label'] == null
    ? ''
    : ' · ${p['role_label']}${p['tab_label'] != null ? ': ${p['tab_label']}' : ''}';

/// The program's name with its lock badge.
class ProgramName extends StatelessWidget {
  const ProgramName(this.p, {super.key, this.size = 15, this.onSunken = false});
  final Json p;
  final double size;
  final bool onSunken;

  @override
  Widget build(BuildContext context) => Wrap(
    spacing: 6,
    runSpacing: 2,
    crossAxisAlignment: WrapCrossAlignment.center,
    children: [
      Text(
        progName(p),
        style: TextStyle(fontWeight: FontWeight.w600, fontSize: size, color: Tokens.of(context).text, height: 1.3),
      ),
      if (!canAct(p)) LockChip(lockLabel(p), note: '${p['note'] ?? adminNote}', onSunken: onSunken),
    ],
  );
}

/// The Actions button of a program or process.
Widget actionsButton(VoidCallback onPressed) => IconButton.outlined(
  tooltip: 'Actions',
  onPressed: onPressed,
  icon: const Icon(Icons.bolt_rounded, size: 20),
);

/// One program (all its processes together): what it is, and a CPU bar with its memory.
class ProgramRow extends StatelessWidget {
  const ProgramRow(this.g, {super.key, this.onAct, this.first = false});
  final Json g;
  final VoidCallback? onAct;
  final bool first;

  @override
  Widget build(BuildContext context) {
    final k = Tokens.of(context);
    final count = (g['count'] as num?) ?? 1;
    final cpu = asNum(g['total_cpu_pct'] ?? g['cpu_pct']);
    final ram = g['total_private_mb'] ?? g['private_mb'];
    final meta = [
      if (about(g).isNotEmpty) about(g),
      if (g['name'] != null) '${g['name']}',
      if (count > 1) plural(count, 'process', 'processes'),
    ].join(' · ');
    final bold = TextStyle(color: k.text, fontWeight: FontWeight.w700);
    final cpuText = Text.rich(
      TextSpan(children: [const TextSpan(text: 'CPU '), TextSpan(text: pct(cpu), style: bold)]),
      style: muted(context, 12.5),
    );
    final memText = Text.rich(
      TextSpan(children: [const TextSpan(text: 'Memory '), TextSpan(text: mem(ram), style: bold)]),
      style: muted(context, 12.5),
    );
    final bar = Bar((cpu ?? 0) / 100, color: k.cpu, height: 6);
    return Container(
      decoration: BoxDecoration(border: first ? null : Border(top: BorderSide(color: k.line))),
      padding: const EdgeInsets.symmetric(vertical: 12),
      child: Row(
        children: [
          Avatar(g),
          const SizedBox(width: 12),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                ProgramName(g),
                if (meta.isNotEmpty || roleText(g).isNotEmpty) Text('$meta${roleText(g)}', style: muted(context)),
                const SizedBox(height: 7),
                LayoutBuilder(
                  builder: (context, box) => box.maxWidth >= 250
                      ? Row(
                          children: [
                            Expanded(child: bar),
                            const SizedBox(width: 10),
                            cpuText,
                            const SizedBox(width: 10),
                            memText,
                          ],
                        )
                      : Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            bar,
                            const SizedBox(height: 5),
                            Wrap(spacing: 12, children: [cpuText, memText]),
                          ],
                        ),
                ),
              ],
            ),
          ),
          if (onAct != null) ...[
            const SizedBox(width: 8),
            canAct(g) ? actionsButton(onAct!) : const SizedBox(width: 40),
          ],
        ],
      ),
    );
  }
}

/// One process: its name, PID, CPU and memory, and what it is in a browser.
class ProcRow extends StatelessWidget {
  const ProcRow(this.p, {super.key, this.onAct, this.first = false, this.below});
  final Json p;
  final VoidCallback? onAct;
  final bool first;

  /// Shown under the details (the Resume / End buttons of a paused program).
  final Widget? below;

  @override
  Widget build(BuildContext context) {
    final k = Tokens.of(context);
    final count = (p['count'] as num?) ?? 1;
    final meta = [
      if (exeName(p).isNotEmpty) exeName(p),
      if (p['pid'] != null) 'PID ${p['pid']}',
      if (count > 1) plural(count, 'process', 'processes'),
      if (p['cpu_pct'] is num) 'CPU ${pct(p['cpu_pct'])}',
      if (p['private_mb'] is num) mem(p['private_mb']),
    ].join(' · ');
    return Container(
      decoration: BoxDecoration(border: first ? null : Border(top: BorderSide(color: k.line))),
      padding: const EdgeInsets.symmetric(vertical: 12),
      child: Row(
        children: [
          Avatar(p),
          const SizedBox(width: 12),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                ProgramName(p),
                Text('$meta${roleText(p)}', style: muted(context)),
                if (below != null) Padding(padding: const EdgeInsets.only(top: 8), child: below),
              ],
            ),
          ),
          if (onAct != null && canAct(p)) ...[const SizedBox(width: 8), actionsButton(onAct!)],
        ],
      ),
    );
  }
}

/// The program an incident is about, on a grey panel.
class FocusRow extends StatelessWidget {
  const FocusRow(this.p, {super.key});
  final Json p;

  @override
  Widget build(BuildContext context) {
    final k = Tokens.of(context);
    final meta = [
      if (about(p).isNotEmpty) about(p),
      if (p['name'] != null) '${p['name']}',
      if (p['pid'] != null) 'PID ${p['pid']}',
      if (p['cpu_pct'] is num) 'CPU ${pct(p['cpu_pct'])}',
      if ((asNum(p['mem_growth_mb']) ?? 0) != 0) 'memory +${asNum(p['mem_growth_mb'])!.round()} MB/min',
      if ((asNum(p['handle_growth']) ?? 0) != 0) 'handles +${asNum(p['handle_growth'])!.round()}/min',
      if ((asNum(p['restarts']) ?? 0) != 0) '${p['restarts']} restarts',
    ].join(' · ');
    return Container(
      margin: const EdgeInsets.only(bottom: 10),
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
      decoration: BoxDecoration(color: k.sunken, borderRadius: BorderRadius.circular(14)),
      child: Row(
        children: [
          Avatar(p, onSunken: true),
          const SizedBox(width: 12),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                ProgramName(p, onSunken: true),
                Text('$meta${roleText(p)}', style: muted(context)),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

/// Remote actions already taken, and whether the PC recovered afterwards.
class CommandList extends StatelessWidget {
  const CommandList(this.cmds, {super.key});
  final List<dynamic> cmds;

  @override
  Widget build(BuildContext context) {
    final k = Tokens.of(context);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        for (final c in cmds.map(asMap))
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 4),
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Padding(
                  padding: const EdgeInsets.only(top: 1),
                  child: Icon(
                    switch (c['status']) {
                      'succeeded' => Icons.check_rounded,
                      'failed' || 'rejected' => Icons.close_rounded,
                      _ => Icons.schedule_rounded,
                    },
                    size: 17,
                    color: k.muted,
                  ),
                ),
                const SizedBox(width: 10),
                Expanded(child: Text.rich(_line(context, c), style: TextStyle(fontSize: 13.5, height: 1.4, color: k.text))),
              ],
            ),
          ),
      ],
    );
  }

  static TextSpan _line(BuildContext context, Json c) {
    final target = asMap(c['target']);
    final result = asMap(c['result']);
    final recovered = result['recovered'];
    final detail = '${result['detail'] ?? ''}';
    return TextSpan(
      children: [
        TextSpan(
          text: '${done[c['action']] ?? c['action']} ${progName(target)}',
          style: const TextStyle(fontWeight: FontWeight.w700),
        ),
        if (target['site'] != null) TextSpan(text: ' (${target['site']})'),
        TextSpan(
          text: ' · ${commandStatus[c['status']] ?? c['status']}'
              '${recovered == true ? ', the PC recovered' : recovered == false ? ', not recovered yet' : ''}',
        ),
        if (detail.isNotEmpty && c['status'] != 'succeeded') TextSpan(text: ' ($detail)', style: muted(context, 13.5)),
        TextSpan(text: ' · ${ago(c['created_at'])}', style: muted(context, 13.5)),
      ],
    );
  }
}

// ------------------------------------------------------------------------ charts --

/// One line of a chart: the value under [key] in each row (times [scale]), against row['ts'].
class ChartSeries {
  const ChartSeries(this.key, this.label, this.color, this.rows, {this.scale = 1});
  final String key, label;
  final Color color;
  final List<Json> rows;
  final double scale;

  double? at(Json r) {
    final v = asNum(r[key]);
    return v == null ? null : v * scale;
  }
}

/// Lines on a 0-100% scale, labelled at their ends. Touch and drag to see the values at a moment.
class LineChart extends StatefulWidget {
  const LineChart({
    super.key,
    required this.series,
    required this.t0,
    required this.t1,
    this.height = 140,
    this.axis,
    this.bands = const [],
    this.label = '',
  });
  final List<ChartSeries> series;
  final num t0, t1;
  final double height;
  final List<String>? axis;

  /// Shaded periods (incidents), as (from, to) times.
  final List<(num, num)> bands;
  final String label;

  @override
  State<LineChart> createState() => _LineChartState();
}

class _LineChartState extends State<LineChart> {
  static const _ends = 96.0; // room for the end labels
  double? _f; // where the finger is, 0..1 across the plot

  Json? _nearest(ChartSeries s, num ts) {
    Json? best;
    for (final r in s.rows) {
      final t = asNum(r['ts']);
      if (t == null || s.at(r) == null) continue;
      if (best == null || (t - ts).abs() < (asNum(best['ts'])! - ts).abs()) best = r;
    }
    return best != null && (asNum(best['ts'])! - ts).abs() <= 180 ? best : null;
  }

  @override
  Widget build(BuildContext context) {
    final k = Tokens.of(context);
    final w = widget;
    final h = w.height;
    double y(double v) => h - 2 - _clamp(v, 0, 100) / 100 * (h - 4);

    // End labels, at least one line apart and inside the plot.
    final ends = <(ChartSeries, double, double)>[];
    for (final s in w.series) {
      for (final r in s.rows.reversed) {
        final v = s.at(r);
        if (v != null) {
          ends.add((s, v, y(v)));
          break;
        }
      }
    }
    ends.sort((a, b) => a.$3.compareTo(b.$3));
    const gap = 17.0;
    final tops = [for (final e in ends) e.$3];
    for (var n = 1; n < tops.length; n++) {
      tops[n] = math.max(tops[n], tops[n - 1] + gap);
    }
    if (tops.isNotEmpty && tops.last > h - gap / 2) {
      final over = tops.last - (h - gap / 2);
      for (var n = 0; n < tops.length; n++) {
        tops[n] -= over;
      }
    }

    return Semantics(
      label: w.label,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          SizedBox(
            height: h,
            child: LayoutBuilder(
              builder: (context, box) {
                final plotW = math.max(40.0, box.maxWidth - _ends);
                final f = _f;
                final ts = f == null ? null : w.t0 + f * (w.t1 - w.t0);
                final vals = ts == null
                    ? const <(ChartSeries, Json)>[]
                    : [
                        for (final s in w.series)
                          if (_nearest(s, ts) case final r?) (s, r),
                      ];
                void touch(Offset p) => setState(() => _f = _clamp(p.dx / plotW, 0, 1));
                return Stack(
                  clipBehavior: Clip.none,
                  children: [
                    Positioned(
                      left: 0,
                      top: 0,
                      width: plotW,
                      height: h,
                      child: Listener(
                        behavior: HitTestBehavior.opaque,
                        onPointerDown: (e) => touch(e.localPosition),
                        onPointerMove: (e) => touch(e.localPosition),
                        onPointerUp: (_) => setState(() => _f = null),
                        onPointerCancel: (_) => setState(() => _f = null),
                        child: CustomPaint(
                          painter: _ChartPainter(
                            series: w.series,
                            t0: w.t0,
                            t1: w.t1,
                            bands: w.bands,
                            grid: k.line,
                            base: k.lineStrong,
                            band: k.tone(Tone.off).$3.withValues(alpha: .22),
                            cursor: vals.isEmpty ? null : f,
                            cursorColor: k.muted,
                          ),
                        ),
                      ),
                    ),
                    for (var n = 0; n < ends.length; n++)
                      Positioned(
                        left: plotW + 10,
                        top: tops[n] - 8.5,
                        child: Row(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            Container(
                              width: 8,
                              height: 8,
                              decoration: BoxDecoration(color: ends[n].$1.color, borderRadius: BorderRadius.circular(2)),
                            ),
                            const SizedBox(width: 5),
                            Text(
                              '${ends[n].$1.label} ',
                              style: TextStyle(fontSize: 12, color: k.muted, height: 1.4),
                            ),
                            Text(
                              pct(ends[n].$2),
                              style: TextStyle(fontSize: 12, color: k.text, fontWeight: FontWeight.w700, height: 1.4),
                            ),
                          ],
                        ),
                      ),
                    if (vals.isNotEmpty && f != null)
                      Positioned(
                        top: 4,
                        left: f * plotW + 14 + 132 > plotW ? math.max(0.0, f * plotW - 146) : f * plotW + 14,
                        width: 132,
                        child: IgnorePointer(child: _Tip(vals)),
                      ),
                  ],
                );
              },
            ),
          ),
          if (w.axis != null)
            Padding(
              padding: const EdgeInsets.only(top: 6, right: _ends),
              child: Row(
                children: [
                  for (var n = 0; n < w.axis!.length; n++)
                    Expanded(
                      child: Text(
                        w.axis![n],
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        textAlign: n == 0
                            ? TextAlign.left
                            : n == w.axis!.length - 1
                            ? TextAlign.right
                            : TextAlign.center,
                        style: muted(context, 12),
                      ),
                    ),
                ],
              ),
            ),
        ],
      ),
    );
  }
}

class _Tip extends StatelessWidget {
  const _Tip(this.vals);
  final List<(ChartSeries, Json)> vals;

  @override
  Widget build(BuildContext context) {
    final k = Tokens.of(context);
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
      decoration: BoxDecoration(
        color: k.card,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: k.line),
        boxShadow: const [BoxShadow(color: Color(0x29101828), blurRadius: 16, offset: Offset(0, 6))],
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        mainAxisSize: MainAxisSize.min,
        children: [
          Text(
            hm(vals.first.$2['ts']),
            style: TextStyle(fontWeight: FontWeight.w700, fontSize: 12.5, color: k.text),
          ),
          for (final (s, r) in vals)
            Padding(
              padding: const EdgeInsets.only(top: 3),
              child: Row(
                children: [
                  Container(
                    width: 8,
                    height: 8,
                    decoration: BoxDecoration(color: s.color, borderRadius: BorderRadius.circular(2)),
                  ),
                  const SizedBox(width: 6),
                  Expanded(child: Text(s.label, style: muted(context, 12.5))),
                  Text(
                    pct(s.at(r)),
                    style: TextStyle(fontWeight: FontWeight.w700, fontSize: 12.5, color: k.text),
                  ),
                ],
              ),
            ),
        ],
      ),
    );
  }
}

class _ChartPainter extends CustomPainter {
  _ChartPainter({
    required this.series,
    required this.t0,
    required this.t1,
    required this.bands,
    required this.grid,
    required this.base,
    required this.band,
    required this.cursor,
    required this.cursorColor,
  });
  final List<ChartSeries> series;
  final num t0, t1;
  final List<(num, num)> bands;
  final Color grid, base, band, cursorColor;
  final double? cursor;

  @override
  void paint(Canvas canvas, Size size) {
    final w = size.width, h = size.height;
    double x(num t) => (t - t0) / math.max(1, t1 - t0) * w;
    double y(double v) => h - 2 - _clamp(v, 0, 100) / 100 * (h - 4);
    final line = Paint()
      ..color = grid
      ..strokeWidth = 1;
    for (final v in const [50.0, 100.0]) {
      canvas.drawLine(Offset(0, y(v)), Offset(w, y(v)), line);
    }
    canvas.drawLine(Offset(0, y(0)), Offset(w, y(0)), line..color = base);
    for (final (a, b) in bands) {
      if (b < t0 || a > t1) continue;
      final xa = x(math.max(t0, a)), xb = x(math.min(t1, b));
      canvas.drawRect(Rect.fromLTWH(xa, 0, math.max(3.0, xb - xa), h), Paint()..color = band);
    }
    for (final s in series) {
      final path = Path();
      num? last;
      for (final r in s.rows) {
        final v = s.at(r), ts = asNum(r['ts']);
        if (v == null || ts == null) continue;
        // break the line across gaps (agent stopped, PC asleep) instead of drawing a ramp
        if (last == null || ts - last > 180) {
          path.moveTo(x(ts), y(v));
        } else {
          path.lineTo(x(ts), y(v));
        }
        last = ts;
      }
      canvas.drawPath(
        path,
        Paint()
          ..color = s.color
          ..style = PaintingStyle.stroke
          ..strokeWidth = 2
          ..strokeJoin = StrokeJoin.round
          ..strokeCap = StrokeCap.round,
      );
    }
    if (cursor != null) {
      final cx = cursor! * w;
      final dash = Paint()
        ..color = cursorColor
        ..strokeWidth = 1;
      for (var yy = 0.0; yy < h; yy += 6) {
        canvas.drawLine(Offset(cx, yy), Offset(cx, math.min(h, yy + 3)), dash);
      }
    }
  }

  @override
  bool shouldRepaint(covariant _ChartPainter old) => true;
}

/// Diverging bars: right (warm) pushed the model towards this cause, left (cool) away from it.
class ShapChart extends StatelessWidget {
  const ShapChart(this.factors, {super.key});
  final List<Json> factors;

  @override
  Widget build(BuildContext context) {
    final k = Tokens.of(context);
    final maxAbs = factors.map((f) => (asNum(f['shap']) ?? 0).abs()).fold<double>(1e-9, math.max);
    Widget key(Color c, String text) => Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        Container(
          width: 10,
          height: 10,
          decoration: BoxDecoration(color: c, borderRadius: BorderRadius.circular(3)),
        ),
        const SizedBox(width: 7),
        Flexible(child: Text(text, style: muted(context, 12.5))),
      ],
    );
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        for (final f in factors)
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 6),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  crossAxisAlignment: CrossAxisAlignment.end,
                  children: [
                    Flexible(
                      child: Text(
                        capitalise('${f['label'] ?? f['feature']}'),
                        style: TextStyle(fontSize: 14, height: 1.35, color: k.text),
                      ),
                    ),
                    const SizedBox(width: 6),
                    Text(fmtVal(f['value']), style: muted(context, 12.5)),
                  ],
                ),
                const SizedBox(height: 5),
                _ShapBar(asNum(f['shap']) ?? 0, maxAbs),
              ],
            ),
          ),
        const SizedBox(height: 8),
        Wrap(
          spacing: 18,
          runSpacing: 6,
          children: [key(k.towards, 'Points to this cause'), key(k.away, 'Points away from it')],
        ),
      ],
    );
  }
}

class _ShapBar extends StatelessWidget {
  const _ShapBar(this.shap, this.maxAbs);
  final double shap, maxAbs;

  @override
  Widget build(BuildContext context) {
    final k = Tokens.of(context);
    return Semantics(
      label: '${shap >= 0 ? 'Towards' : 'Away from'} this cause: ${shap.abs().toStringAsFixed(2)}',
      child: SizedBox(
        height: 16,
        child: LayoutBuilder(
          builder: (context, box) {
            final half = box.maxWidth / 2;
            final bw = math.max(1.0, shap.abs() / maxAbs * half);
            return Stack(
              children: [
                Positioned(left: half - .5, top: 0, bottom: 0, width: 1, child: ColoredBox(color: k.lineStrong)),
                Positioned(
                  left: shap >= 0 ? half : half - bw,
                  width: bw,
                  top: 3,
                  height: 10,
                  child: DecoratedBox(
                    decoration: BoxDecoration(
                      color: shap >= 0 ? k.towards : k.away,
                      borderRadius: shap >= 0
                          ? const BorderRadius.horizontal(right: Radius.circular(4))
                          : const BorderRadius.horizontal(left: Radius.circular(4)),
                    ),
                  ),
                ),
              ],
            );
          },
        ),
      ),
    );
  }
}

// ---------------------------------------------------------------- loading, errors --

class ErrorBox extends StatelessWidget {
  const ErrorBox(this.error, {super.key, this.onRetry});
  final Object error;
  final VoidCallback? onRetry;

  @override
  Widget build(BuildContext context) => ListView(
    padding: page,
    children: [
      const SizedBox(height: 40),
      EmptyState(
        Icons.cloud_off_rounded,
        '$error',
        action: onRetry == null ? null : FilledButton.tonal(onPressed: onRetry, child: const Text('Try again')),
      ),
    ],
  );
}

void snack(BuildContext context, String msg) {
  ScaffoldMessenger.of(context)
    ..hideCurrentSnackBar()
    ..showSnackBar(SnackBar(content: Text(msg)));
}

/// Loads data, shows a spinner / error, refreshes on pull and (optionally) every [every].
class Loader<T> extends StatefulWidget {
  const Loader({super.key, required this.load, required this.builder, this.every});
  final Future<T> Function() load;
  final Widget Function(BuildContext context, T data, Future<void> Function() reload) builder;
  final Duration? every;
  @override
  State<Loader<T>> createState() => _LoaderState<T>();
}

class _LoaderState<T> extends State<Loader<T>> {
  T? _data;
  Object? _error;
  bool _busy = false;
  Timer? _timer;

  @override
  void initState() {
    super.initState();
    _reload();
    if (widget.every != null) {
      _timer = Timer.periodic(widget.every!, (_) {
        // Do not refresh behind a dialog or bottom sheet the user is working in.
        if (mounted && (ModalRoute.of(context)?.isCurrent ?? true)) _reload(quiet: true);
      });
    }
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  Future<void> _reload({bool quiet = false}) async {
    if (_busy) return;
    _busy = true;
    try {
      final d = await widget.load();
      if (mounted) {
        setState(() {
          _data = d;
          _error = null;
        });
      }
    } catch (e) {
      if (mounted && (!quiet || _data == null)) setState(() => _error = e);
    } finally {
      _busy = false;
    }
  }

  @override
  Widget build(BuildContext context) {
    Widget body;
    if (_error != null && _data == null) {
      body = ErrorBox(_error!, onRetry: _reload);
    } else if (_data == null) {
      return const Center(child: CircularProgressIndicator());
    } else {
      body = widget.builder(context, _data as T, _reload);
    }
    return RefreshIndicator(onRefresh: _reload, child: body);
  }
}

/// Signals that the current screen should re-read the server (after an action).
typedef Reload = Future<void> Function();

extension ApiX on Api {
  Future<List<dynamic>> list(String path) async => asList(await get(path));
}
