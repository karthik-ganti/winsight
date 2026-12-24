// Wording shared with the web dashboard (web/ui.js), plus small formatters.
import 'theme.dart';

const causes = {
  'cpu_runaway': 'Runaway CPU process',
  'memory_leak': 'Memory leak / exhaustion',
  'disk_bottleneck': 'Disk bottleneck',
  'resource_leak': 'Handle / thread leak',
  'app_crash': 'Application crashes',
  'normal_heavy': 'Legitimate heavy workload',
  'suspicious': 'Suspicious activity',
  'normal': 'No known fault pattern',
  'suspicious_upload': 'Suspicious upload (data leaving the PC)',
  'network_scan': 'Network scan / worm-like',
  'network_flood': 'Packet flood from the network',
};

const kinds = {
  'predicted': 'Slowdown predicted',
  'slowdown': 'Slowdown',
  'exhaustion': 'Memory exhaustion',
  'failure': 'Failures',
  'suspicious': 'Suspicious activity',
  'network': 'Unusual network activity',
};

/// The one-line headline for a PC with an open incident of this kind.
const headlines = {
  'predicted': 'May slow down soon',
  'slowdown': 'Slowing down',
  'exhaustion': 'Running out of memory',
  'failure': 'Programs keep failing',
  'suspicious': 'Suspicious activity',
  'network': 'Unusual network activity',
};

/// Icon names per incident kind (the same names as the website's icon set).
const kindIcons = {
  'predicted': 'trend',
  'slowdown': 'gauge',
  'exhaustion': 'memory',
  'failure': 'alert',
  'suspicious': 'shield',
  'network': 'wifi',
};

const statuses = {'open': 'Open', 'acknowledged': 'Acknowledged', 'resolved': 'Resolved', 'interrupted': 'Agent stopped'};
const states = {'ok': 'Healthy', 'warning': 'Warning', 'incident': 'Problem', 'offline': 'Offline'};

/// Remote actions: (what the choice says, what it does).
const actions = {
  'close_tab': ('Close the browser tab', 'Closes only that tab. The rest of the browser keeps running.'),
  'discard_tab': ('Discard the tab', 'Frees the tab\'s memory. It stays in the tab bar and reloads when opened.'),
  'suspend': ('Pause it', 'Suspends the program: it stops using the CPU until you resume it.'),
  'lower_priority': ('Lower its priority', 'It keeps running, but other programs go first.'),
  'terminate': ('End it', 'Closes the program at once. Unsaved work in it is lost.'),
  'resume': ('Resume it', 'Lets a paused program run again.'),
};
const tabActions = ['close_tab', 'discard_tab'];

/// An action already taken, as a sentence start: "Paused Python".
const done = {
  'close_tab': 'Closed a tab of',
  'discard_tab': 'Discarded a tab of',
  'suspend': 'Paused',
  'lower_priority': 'Lowered the priority of',
  'terminate': 'Ended',
  'resume': 'Resumed',
};
const commandStatus = {
  'pending': 'Waiting for the PC',
  'delivered': 'Sent to the PC',
  'succeeded': 'Done',
  'failed': 'Failed',
  'rejected': 'Refused by the PC',
  'expired': 'Expired',
};

const resources = {
  'cpu': 'High CPU use',
  'memory': 'High memory use',
  'disk': 'Heavy disk use',
  'network': 'Heavy network use',
};

typedef Json = Map<String, dynamic>;

Json asMap(dynamic v) => v is Map ? v.cast<String, dynamic>() : <String, dynamic>{};
List<dynamic> asList(dynamic v) => v is List ? v : const [];
double? asNum(dynamic v) => v is num ? v.toDouble() : null;

String kindText(String? k) => kinds[k] ?? k ?? 'Incident';
String statusText(String? s) => statuses[s] ?? capitalise(s ?? '-');

/// Plain program name (agent 0.8.1+): "Google Chrome" instead of chrome.exe.
String progName(Json p) => '${p['display_name'] ?? p['name'] ?? '?'}';

/// What the program is, in a few words ("Web browser", "Antivirus built into Windows"), or ''.
String about(Json p) => '${p['about'] ?? ''}';

/// The file name when it differs from the plain name, else ''.
String exeName(Json p) {
  final d = p['display_name'] as String?, n = '${p['name'] ?? ''}';
  if (d == null || d.toLowerCase() == n.toLowerCase().replaceAll(RegExp(r'\.exe$'), '')) return '';
  return n;
}

/// False for programs WinSight may not change: part of Windows or services with admin rights.
bool canAct(Json p) => p['can_act'] != false;

String lockLabel(Json p) => p['category'] == 'windows' ? 'Windows' : 'Admin only';

const adminNote =
    'Programs marked Windows or Admin only are part of Windows or run with administrator (SYSTEM) rights. '
    'WinSight runs without those rights on purpose, so it only reports them.';

String mem(dynamic mb) {
  if (mb is! num) return '-';
  return mb >= 1024 ? '${(mb / 1024).toStringAsFixed(1)} GB' : '${mb.round()} MB';
}

String plural(num n, String one, [String? many]) => '$n ${n == 1 ? one : (many ?? '${one}s')}';

String consumerLabel(Json c) {
  final tab = asMap(c['tab']);
  if (tab['label'] != null) return '${tab['label']} in ${c['name']}';
  final services = asList(c['services']);
  final count = (c['count'] as num?) ?? 1;
  return '${c['name']}${services.isNotEmpty ? ' (${services.first})' : ''}${count > 1 ? ' ×$count' : ''}';
}

/// What caused an incident: the diagnosis or, for "normal" (no known fault pattern),
/// the bottleneck resource and the processes the load came from.
String causeText(Json i) {
  final cause = i['cause'] as String?;
  if (cause != 'normal') return causes[cause] ?? cause ?? '-';
  final ev = asMap(i['evidence']);
  final at = asMap(ev['attribution']);
  final consumers = asList(at['consumers']);
  if (consumers.isNotEmpty) {
    return '${resources[at['resource']] ?? 'Load'}: ${consumers.map((c) => consumerLabel(asMap(c))).join(', ')}';
  }
  final top = asMap(ev['top_process']);
  return top['name'] != null ? 'Busiest process: ${top['name']}' : causes['normal']!;
}

/// The plain sentence behind an incident: who is doing what.
String incidentLine(Json i) {
  final top = asMap(asMap(i['evidence'])['top_process']);
  final p = top.isEmpty ? '' : progName(top);
  switch (i['cause']) {
    case 'cpu_runaway':
      return p.isNotEmpty ? '$p is using most of the CPU.' : 'One program is using most of the CPU.';
    case 'memory_leak':
      return p.isNotEmpty ? 'Memory is filling up. $p is growing fastest.' : 'Memory is filling up.';
    case 'disk_bottleneck':
      return p.isNotEmpty ? 'The disk is overloaded, mostly by $p.' : 'The disk is overloaded.';
    case 'resource_leak':
      return '${p.isNotEmpty ? p : 'A program'} keeps opening handles or threads.';
    case 'app_crash':
      return '${p.isNotEmpty ? p : 'A program'} keeps crashing.';
    case 'normal_heavy':
      return p.isNotEmpty ? 'A heavy but normal workload: $p.' : 'A heavy but normal workload.';
    case 'suspicious':
      return p.isNotEmpty ? '$p is behaving like malware might.' : 'Activity that looks suspicious.';
    case 'suspicious_upload':
      return 'Data is leaving the PC in the background.';
    case 'network_scan':
      return 'A program is contacting many other computers.';
    case 'network_flood':
      return 'A flood of packets is arriving from the network.';
    case 'normal':
      return '${causeText(i)}.';
    default:
      return '${i['summary'] ?? causeText(i)}';
  }
}

Tone incidentTone(Json i) => switch (i['status']) {
  'resolved' => Tone.ok,
  'interrupted' => Tone.off,
  _ => i['kind'] == 'predicted' ? Tone.warn : Tone.bad,
};

/// How a PC is doing, in one headline and one sentence.
class Health {
  const Health(this.tone, this.icon, this.chip, this.title, this.text);
  final Tone tone;

  /// An icon name: one of [kindIcons]' values, or 'unplug' / 'check'.
  final String icon;
  final String chip, title, text;
}

Health health({
  String? state,
  bool? online,
  dynamic risk,
  List<dynamic> programs = const [],
  Json? incident,
  dynamic lastSeen,
}) {
  if (online == false) {
    return Health(Tone.off, 'unplug', 'Offline', 'Offline', 'Last seen ${ago(lastSeen)}. The numbers below are from then.');
  }
  if (incident != null) {
    final warn = incident['kind'] == 'predicted';
    return Health(
      warn ? Tone.warn : Tone.bad,
      kindIcons[incident['kind']] ?? 'alert',
      warn ? 'Warning' : 'Problem',
      headlines[incident['kind']] ?? kindText(incident['kind'] as String?),
      incidentLine(incident),
    );
  }
  if (state == 'incident') {
    return Health(Tone.bad, 'gauge', 'Problem', 'Slowing down', 'Slowdown risk is ${pct01(risk)}. WinSight is working out why.');
  }
  if (state == 'warning') {
    return Health(Tone.warn, 'trend', 'Warning', 'May slow down soon', 'Slowdown risk is ${pct01(risk)}, and rising.');
  }
  final top = programs.isEmpty ? null : asMap(programs.first);
  return Health(
    Tone.ok,
    'check',
    'Healthy',
    'Running smoothly',
    top == null ? 'Nothing unusual.' : 'Nothing unusual. Busiest program: ${progName(top)}.',
  );
}

String pct(dynamic v) => v is num ? '${v.round()}%' : '-';
String pct01(dynamic v) => v is num ? '${(v * 100).round()}%' : '-';

String rate(dynamic bps) {
  if (bps is! num) return '-';
  return bps >= 1048576 ? '${(bps / 1048576).toStringAsFixed(1)} MB/s' : '${(bps / 1024).round()} KB/s';
}

/// SHAP inputs come in many units; show them the way a person would write them.
String fmtVal(dynamic v) {
  if (v == null) return '';
  if (v is! num) return '$v';
  final a = v.abs();
  String trim(String s) => s.contains('.') ? s.replaceAll(RegExp(r'0+$'), '').replaceAll(RegExp(r'\.$'), '') : s;
  if (a >= 1000) return v.round().toString().replaceAllMapped(RegExp(r'\B(?=(\d{3})+(?!\d))'), (_) => ',');
  if (a >= 100) return '${v.round()}';
  return trim(v.toStringAsFixed(a >= 10 ? 1 : 2));
}

String capitalise(String s) => s.isEmpty ? s : s[0].toUpperCase() + s.substring(1);

const _months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
String _two(int n) => n.toString().padLeft(2, '0');

DateTime _local(num ts) => DateTime.fromMillisecondsSinceEpoch((ts * 1000).round()).toLocal();

String clock(dynamic ts) {
  if (ts is! num) return '-';
  final d = _local(ts);
  return '${_two(d.hour)}:${_two(d.minute)}:${_two(d.second)}';
}

String hm(dynamic ts) {
  if (ts is! num) return '-';
  final d = _local(ts);
  return '${_two(d.hour)}:${_two(d.minute)}';
}

/// "Today", "Yesterday" or "21 Dec".
String day(dynamic ts) {
  if (ts is! num) return '-';
  final d = _local(ts), now = DateTime.now();
  final days = DateTime(now.year, now.month, now.day).difference(DateTime(d.year, d.month, d.day)).inDays;
  return days == 0 ? 'Today' : days == 1 ? 'Yesterday' : '${d.day} ${_months[d.month - 1]}';
}

/// "today 23:35", "yesterday 09:10", "21 Dec, 18:02"
String when(dynamic ts) {
  if (ts is! num) return '-';
  final dd = day(ts);
  return dd == 'Today' || dd == 'Yesterday' ? '${dd.toLowerCase()} ${hm(ts)}' : '$dd, ${hm(ts)}';
}

String ago(dynamic ts) {
  if (ts is! num) return 'never';
  final s = DateTime.now().millisecondsSinceEpoch / 1000 - ts;
  if (s < 60) return '${s.clamp(0, 59).round()} s ago';
  if (s < 3600) return '${(s / 60).round()} min ago';
  if (s < 86400) return '${(s / 3600).round()} h ago';
  return when(ts);
}

String dur(num a, [num? b]) {
  final s = ((b ?? DateTime.now().millisecondsSinceEpoch / 1000) - a).clamp(0, double.infinity);
  return s < 90 ? '${s.round()} s' : s < 5400 ? '${(s / 60).round()} min' : '${(s / 3600).toStringAsFixed(1)} h';
}
