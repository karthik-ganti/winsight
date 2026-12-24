// WinSight's look, the same design system as the website and the desktop app (web/style.css):
// calm surfaces, one blue accent, and colour only where it means something. Green, amber and red
// are for status; the chart colours are a colour-blind-safe set that follows the measure.
import 'package:flutter/material.dart';

const winsightBlue = Color(0xFF1F5FBF);
const brand = winsightBlue;

/// Status tones: healthy, warning, problem, offline / unknown.
enum Tone { ok, warn, bad, off }

/// The design tokens (web/style.css :root), light and dark.
@immutable
class Tokens extends ThemeExtension<Tokens> {
  const Tokens({
    required this.bg,
    required this.card,
    required this.sunken,
    required this.text,
    required this.muted,
    required this.faint,
    required this.line,
    required this.lineStrong,
    required this.brand,
    required this.onBrand,
    required this.brandSoft,
    required this.tones,
    required this.cpu,
    required this.memory,
    required this.risk,
    required this.disk,
    required this.towards,
    required this.away,
  });

  final Color bg, card, sunken, text, muted, faint, line, lineStrong, brand, onBrand, brandSoft;

  /// For each tone: (text colour, soft background, dot / bar colour)
  final Map<Tone, (Color, Color, Color)> tones;

  /// Chart series: CPU, memory, slowdown risk, disk (validated, colour-blind-safe set).
  final Color cpu, memory, risk, disk;

  /// SHAP bars: towards / away from the diagnosis.
  final Color towards, away;

  static const light = Tokens(
    bg: Color(0xFFF4F6FA),
    card: Colors.white,
    sunken: Color(0xFFEFF2F7),
    text: Color(0xFF101828),
    muted: Color(0xFF5B6779),
    faint: Color(0xFF8B96A7),
    line: Color(0xFFE5E9F0),
    lineStrong: Color(0xFFD3D9E3),
    brand: winsightBlue,
    onBrand: Colors.white,
    brandSoft: Color(0xFFE9F0FB),
    tones: {
      Tone.ok: (Color(0xFF0F7553), Color(0xFFE4F4EC), Color(0xFF18A06F)),
      Tone.warn: (Color(0xFF965400), Color(0xFFFDF0D8), Color(0xFFEEA200)),
      Tone.bad: (Color(0xFFC22C36), Color(0xFFFCEBEB), Color(0xFFE0444E)),
      Tone.off: (Color(0xFF5F6B7D), Color(0xFFEDF0F4), Color(0xFFA2ACBA)),
    },
    cpu: Color(0xFF257DE0),
    memory: Color(0xFFF47230),
    risk: Color(0xFF00B894),
    disk: Color(0xFFF2A600),
    towards: Color(0xFFEC4647),
    away: Color(0xFF257DE0),
  );

  static const dark = Tokens(
    bg: Color(0xFF0B1017),
    card: Color(0xFF131A24),
    sunken: Color(0xFF1A2330),
    text: Color(0xFFE8EDF4),
    muted: Color(0xFF9EABBD),
    faint: Color(0xFF6E7B8E),
    line: Color(0xFF222D3B),
    lineStrong: Color(0xFF2F3C4E),
    brand: Color(0xFF6EA8FF),
    onBrand: Color(0xFF06101F),
    brandSoft: Color(0x246EA8FF),
    tones: {
      Tone.ok: (Color(0xFF4CD895), Color(0x1F4CD895), Color(0xFF3CC987)),
      Tone.warn: (Color(0xFFF6BD55), Color(0x21F6BD55), Color(0xFFF2AD2E)),
      Tone.bad: (Color(0xFFFF8A92), Color(0x21FF8A92), Color(0xFFFF6B75)),
      Tone.off: (Color(0xFFA3AEBE), Color(0x1FA3AEBE), Color(0xFF6F7B8D)),
    },
    cpu: Color(0xFF338CED),
    memory: Color(0xFFE76624),
    risk: Color(0xFF00A888),
    disk: Color(0xFFD28E05),
    towards: Color(0xFFEB6263),
    away: Color(0xFF338CED),
  );

  static Tokens of(BuildContext context) => Theme.of(context).extension<Tokens>() ?? light;

  (Color, Color, Color) tone(Tone t) => tones[t]!;

  @override
  Tokens copyWith() => this;

  @override
  Tokens lerp(ThemeExtension<Tokens>? other, double t) => t < .5 || other is! Tokens ? this : other;
}

ThemeData winsightTheme(Brightness b) {
  final k = b == Brightness.dark ? Tokens.dark : Tokens.light;
  final scheme = ColorScheme.fromSeed(
    seedColor: winsightBlue,
    brightness: b,
    dynamicSchemeVariant: DynamicSchemeVariant.fidelity,
  ).copyWith(
    primary: k.brand,
    onPrimary: k.onBrand,
    primaryContainer: k.brandSoft,
    onPrimaryContainer: k.brand,
    secondaryContainer: k.brandSoft,
    onSecondaryContainer: k.brand,
    surface: k.card,
    onSurface: k.text,
    onSurfaceVariant: k.muted,
    surfaceContainerLowest: k.card,
    surfaceContainerLow: k.card,
    surfaceContainer: k.card,
    surfaceContainerHigh: k.card,
    surfaceContainerHighest: k.sunken,
    outline: k.lineStrong,
    outlineVariant: k.line,
    error: k.tone(Tone.bad).$3,
  );
  final shape12 = RoundedRectangleBorder(borderRadius: BorderRadius.circular(12));
  // Text styles come from Material's text theme, so they keep its font (Roboto on Android).
  final tt = ThemeData(useMaterial3: true, brightness: b, colorScheme: scheme).textTheme;
  final label = tt.labelLarge!.copyWith(fontSize: 15, fontWeight: FontWeight.w600, letterSpacing: .1);
  OutlineInputBorder field(Color c, [double w = 1]) =>
      OutlineInputBorder(borderRadius: BorderRadius.circular(12), borderSide: BorderSide(color: c, width: w));
  return ThemeData(
    useMaterial3: true,
    brightness: b,
    colorScheme: scheme,
    scaffoldBackgroundColor: k.bg,
    canvasColor: k.bg,
    dividerColor: k.line,
    extensions: [k],
    appBarTheme: AppBarTheme(
      backgroundColor: k.bg,
      foregroundColor: k.text,
      surfaceTintColor: Colors.transparent,
      elevation: 0,
      scrolledUnderElevation: 0,
      titleTextStyle: tt.titleLarge!.copyWith(fontSize: 20, fontWeight: FontWeight.w700, color: k.text, letterSpacing: -.2),
    ),
    cardTheme: CardThemeData(
      color: k.card,
      surfaceTintColor: Colors.transparent,
      elevation: 0,
      margin: EdgeInsets.zero,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16), side: BorderSide(color: k.line)),
    ),
    dividerTheme: DividerThemeData(color: k.line, space: 1, thickness: 1),
    navigationBarTheme: NavigationBarThemeData(
      backgroundColor: k.card,
      surfaceTintColor: Colors.transparent,
      indicatorColor: k.brandSoft,
      elevation: 0,
      height: 68,
      labelTextStyle: WidgetStateProperty.resolveWith(
        (s) => tt.labelMedium!.copyWith(
          fontSize: 12,
          fontWeight: FontWeight.w600,
          color: s.contains(WidgetState.selected) ? k.brand : k.muted,
        ),
      ),
      iconTheme: WidgetStateProperty.resolveWith(
        (s) => IconThemeData(size: 24, color: s.contains(WidgetState.selected) ? k.brand : k.muted),
      ),
    ),
    filledButtonTheme: FilledButtonThemeData(
      style: FilledButton.styleFrom(minimumSize: const Size(0, 46), shape: shape12, textStyle: label),
    ),
    outlinedButtonTheme: OutlinedButtonThemeData(
      style: OutlinedButton.styleFrom(
        minimumSize: const Size(0, 44),
        shape: shape12,
        textStyle: label,
        foregroundColor: k.text,
        side: BorderSide(color: k.lineStrong),
      ),
    ),
    textButtonTheme: TextButtonThemeData(
      style: TextButton.styleFrom(shape: shape12, textStyle: label.copyWith(fontSize: 14)),
    ),
    inputDecorationTheme: InputDecorationTheme(
      filled: true,
      fillColor: k.card,
      border: field(k.lineStrong),
      enabledBorder: field(k.lineStrong),
      focusedBorder: field(k.brand, 2),
      contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 14),
    ),
    snackBarTheme: SnackBarThemeData(
      behavior: SnackBarBehavior.floating,
      backgroundColor: b == Brightness.dark ? const Color(0xFFE8EDF4) : const Color(0xFF101828),
      contentTextStyle: tt.bodyMedium!.copyWith(color: b == Brightness.dark ? const Color(0xFF0B1017) : Colors.white, fontSize: 14),
      shape: shape12,
    ),
    bottomSheetTheme: BottomSheetThemeData(
      backgroundColor: k.card,
      surfaceTintColor: Colors.transparent,
      shape: const RoundedRectangleBorder(borderRadius: BorderRadius.vertical(top: Radius.circular(22))),
    ),
    dialogTheme: DialogThemeData(
      backgroundColor: k.card,
      surfaceTintColor: Colors.transparent,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(20)),
    ),
    progressIndicatorTheme: ProgressIndicatorThemeData(color: k.brand),
    expansionTileTheme: ExpansionTileThemeData(
      tilePadding: EdgeInsets.zero,
      childrenPadding: EdgeInsets.zero,
      shape: const Border(),
      collapsedShape: const Border(),
      iconColor: k.muted,
      collapsedIconColor: k.muted,
    ),
  );
}
