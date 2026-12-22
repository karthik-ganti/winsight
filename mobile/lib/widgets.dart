// Building blocks shared by the screens.
import 'dart:async';

import 'package:flutter/material.dart';

import 'api.dart';
import 'labels.dart';

const brand = Color(0xFF1F5FBF);

Color stateColor(BuildContext context, String? s) {
  switch (s) {
    case 'ok':
    case 'resolved':
      return const Color(0xFF1B8A5A);
    case 'warning':
    case 'acknowledged':
      return const Color(0xFFC97A00);
    case 'incident':
    case 'open':
      return const Color(0xFFC62F3A);
    default:
      return const Color(0xFF8A94A6);
  }
}

class Pill extends StatelessWidget {
  const Pill(this.text, {super.key});
  final String? text;
  @override
  Widget build(BuildContext context) => Container(
    padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 3),
    decoration: BoxDecoration(color: stateColor(context, text), borderRadius: BorderRadius.circular(99)),
    child: Text(
      (text ?? '-').toUpperCase(),
      style: const TextStyle(color: Colors.white, fontSize: 11, fontWeight: FontWeight.w700, letterSpacing: .4),
    ),
  );
}

class Section extends StatelessWidget {
  const Section({super.key, this.title, required this.children, this.subtitle});
  final String? title;
  final String? subtitle;
  final List<Widget> children;
  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    return Card(
      margin: const EdgeInsets.fromLTRB(12, 6, 12, 6),
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            if (title != null) Text(title!, style: t.titleMedium?.copyWith(fontWeight: FontWeight.w700)),
            if (subtitle != null)
              Padding(
                padding: const EdgeInsets.only(top: 4),
                child: Text(subtitle!, style: muted(context)),
              ),
            if (title != null || subtitle != null) const SizedBox(height: 10),
            ...children,
          ],
        ),
      ),
    );
  }
}

TextStyle muted(BuildContext context) => TextStyle(fontSize: 13, color: Theme.of(context).colorScheme.onSurfaceVariant);

class Metric {
  const Metric(this.value, this.label);
  final String value;
  final String label;
}

class MetricGrid extends StatelessWidget {
  const MetricGrid(this.items, {super.key});
  final List<Metric> items;
  @override
  Widget build(BuildContext context) {
    final bg = Theme.of(context).colorScheme.surfaceContainerHighest;
    return LayoutBuilder(
      builder: (context, box) {
        final cols = items.length >= 4 && box.maxWidth < 360 ? 2 : items.length.clamp(1, 4);
        final w = (box.maxWidth - (cols - 1) * 8) / cols;
        return Wrap(
          spacing: 8,
          runSpacing: 8,
          children: [
            for (final m in items)
              Container(
                width: w,
                padding: const EdgeInsets.symmetric(vertical: 8, horizontal: 4),
                decoration: BoxDecoration(color: bg, borderRadius: BorderRadius.circular(8)),
                child: Column(
                  children: [
                    Text(
                      m.value,
                      textAlign: TextAlign.center,
                      maxLines: 3,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(fontSize: m.value.length > 12 ? 13 : 19, fontWeight: FontWeight.w700),
                    ),
                    const SizedBox(height: 2),
                    Text(m.label, textAlign: TextAlign.center, style: muted(context).copyWith(fontSize: 11)),
                  ],
                ),
              ),
          ],
        );
      },
    );
  }
}

class Bullets extends StatelessWidget {
  const Bullets(this.items, {super.key});
  final List<String> items;
  @override
  Widget build(BuildContext context) => Column(
    crossAxisAlignment: CrossAxisAlignment.start,
    children: [
      for (final s in items)
        Padding(
          padding: const EdgeInsets.symmetric(vertical: 3),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              const Text('•  '),
              Expanded(child: Text(capitalise(s))),
            ],
          ),
        ),
    ],
  );
}

/// CPU, memory and slowdown risk over the last hour (from the agent's snapshots).
class Sparkline extends StatelessWidget {
  const Sparkline(this.snaps, {super.key});
  final List<dynamic> snaps;
  static const series = [
    ('cpu_pct', 1.0, brand, 'CPU'),
    ('mem_pct', 1.0, Color(0xFF8A94A6), 'Memory'),
    ('risk', 100.0, Color(0xFFC62F3A), 'Risk'),
  ];

  @override
  Widget build(BuildContext context) {
    if (snaps.length < 2) return Text('The chart appears after a few heartbeats.', style: muted(context));
    final t0 = asNum(asMap(snaps.first)['ts']) ?? 0;
    final t1 = asNum(asMap(snaps.last)['ts']) ?? t0 + 1;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        SizedBox(
          height: 90,
          width: double.infinity,
          child: CustomPaint(painter: _SparkPainter(snaps, Theme.of(context).dividerColor)),
        ),
        const SizedBox(height: 6),
        Wrap(
          spacing: 14,
          children: [
            for (final s in series)
              Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Container(width: 10, height: 10, color: s.$3),
                  const SizedBox(width: 4),
                  Text(s.$4, style: muted(context)),
                ],
              ),
            Text('last ${((t1 - t0) / 60).round()} min', style: muted(context)),
          ],
        ),
      ],
    );
  }
}

class _SparkPainter extends CustomPainter {
  _SparkPainter(this.snaps, this.grid);
  final List<dynamic> snaps;
  final Color grid;

  @override
  void paint(Canvas canvas, Size size) {
    final rows = snaps.map(asMap).toList();
    final t0 = asNum(rows.first['ts']) ?? 0;
    final t1 = asNum(rows.last['ts']) ?? t0 + 1;
    final span = (t1 - t0).abs() < 1 ? 1 : t1 - t0;
    canvas.drawLine(Offset(0, size.height - 1), Offset(size.width, size.height - 1), Paint()..color = grid);
    for (final (key, scale, color, _) in Sparkline.series) {
      final path = Path();
      var started = false;
      for (final r in rows) {
        final v = asNum(r[key]);
        final ts = asNum(r['ts']);
        if (v == null || ts == null) continue;
        final x = (ts - t0) / span * size.width;
        final y = size.height - ((v * scale / 100).clamp(0, 1)) * (size.height - 4) - 2;
        if (started) {
          path.lineTo(x, y);
        } else {
          path.moveTo(x, y);
          started = true;
        }
      }
      canvas.drawPath(
        path,
        Paint()
          ..color = color
          ..style = PaintingStyle.stroke
          ..strokeWidth = 2
          ..strokeJoin = StrokeJoin.round,
      );
    }
  }

  @override
  bool shouldRepaint(covariant _SparkPainter old) => old.snaps != snaps;
}

class ErrorBox extends StatelessWidget {
  const ErrorBox(this.error, {super.key, this.onRetry});
  final Object error;
  final VoidCallback? onRetry;
  @override
  Widget build(BuildContext context) => ListView(
    children: [
      Padding(
        padding: const EdgeInsets.all(24),
        child: Column(
          children: [
            const Icon(Icons.cloud_off, size: 40),
            const SizedBox(height: 10),
            Text('$error', textAlign: TextAlign.center),
            if (onRetry != null) ...[
              const SizedBox(height: 12),
              FilledButton.tonal(onPressed: onRetry, child: const Text('Try again')),
            ],
          ],
        ),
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

/// "Windows" / "Admin only" badge for programs WinSight may not change; tap for the reason.
class LockChip extends StatelessWidget {
  const LockChip(this.label, {super.key, this.note});
  final String label;
  final String? note;

  @override
  Widget build(BuildContext context) {
    final color = Theme.of(context).colorScheme.onSurfaceVariant;
    final chip = Container(
      padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 1),
      decoration: BoxDecoration(border: Border.all(color: color), borderRadius: BorderRadius.circular(99)),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Icon(Icons.lock_outline, size: 12, color: color),
          const SizedBox(width: 3),
          Text(label, style: TextStyle(fontSize: 11, fontWeight: FontWeight.w600, color: color)),
        ],
      ),
    );
    if (note == null) return chip;
    return InkWell(
      borderRadius: BorderRadius.circular(99),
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
