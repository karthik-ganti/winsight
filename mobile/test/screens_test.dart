// Renders every screen with demo data from a fake server: catches crashes, layout overflow
// and wrong API wiring without a phone or emulator.
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:winsight/api.dart';
import 'package:winsight/labels.dart';
import 'package:winsight/screens/device.dart';
import 'package:winsight/screens/devices.dart';
import 'package:winsight/screens/incident.dart';
import 'package:winsight/screens/incidents.dart';
import 'package:winsight/screens/settings.dart';

final now = DateTime.now().millisecondsSinceEpoch / 1000;

final device = {
  'id': 'd1',
  'name': 'Laptop',
  'hostname': 'demo-pc',
  'os': 'Windows 11 Home',
  'agent_version': '0.8.0',
  'last_seen': now - 5,
  'online': true,
  'state': 'incident',
  'risk': 0.91,
  'status': {
    'cpu_pct': 97.0,
    'mem_pct': 66.0,
    'commit_pct': 62.0,
    'disk_busy_pct': 4.0,
    'net_sent_bps': 3.1e6,
    'net_recv_bps': 2.4e5,
    'top_processes': [
      {'pid': 8124, 'name': 'stress_cpu.exe', 'cpu_pct': 96.0, 'private_mb': 42, 'create_time': now - 600},
      {
        'pid': 4410,
        'name': 'chrome.exe',
        'cpu_pct': 11.0,
        'private_mb': 820,
        'role': 'tab',
        'role_label': 'Chrome tab',
        'tab_label': 'www.youtube.com (hidden tab)',
        'tabs': [
          {'site': 'www.youtube.com', 'tab_id': 31, 'title': 'Lo-fi beats', 'audible': true, 'frame': 'main'},
        ],
      },
    ],
    'suspended': [
      {'pid': 999, 'name': 'paused_app.exe'},
    ],
    'top_network': [
      {'pid': 7720, 'name': 'svc_update.pyw', 'net_bps': 3.0e6, 'remote_ips_60s': 1, 'half_open': 0},
    ],
  },
};

final cpuIncident = {
  'id': 'i1',
  'device_id': 'd1',
  'kind': 'slowdown',
  'status': 'open',
  'started_at': now - 240,
  'risk': 0.91,
  'cause': 'cpu_runaway',
  'confidence': 0.94,
  'uncertain': false,
  'summary': 'stress_cpu.exe is using 96% CPU; the PC is slowing down.',
  'explanation': [
    {'feature': 'cpu', 'label': 'CPU use (1 min)', 'value': 97.2, 'shap': 2.1},
    {'feature': 'mem', 'label': 'Memory growth (MB/min)', 'value': 2, 'shap': -0.6},
  ],
  'evidence': {
    'top_process': {'pid': 8124, 'name': 'stress_cpu.exe', 'cpu_pct': 96.0, 'create_time': now - 600},
    'warning_reasons': ['CPU use has been above 95% for 2 minutes'],
    'time_to_impact_s': 40,
    'timeline': [
      for (var i = 0; i < 15; i++) {'ts': now - 240 + 5 * i, 'state': 'incident', 'risk': 0.8, 'cause': 'cpu_runaway'},
    ],
  },
  'recommendations': ['Suspend or end stress_cpu.exe if you do not need it'],
  'commands': [
    {
      'id': 'c1',
      'action': 'suspend',
      'target': {'pid': 8124, 'name': 'stress_cpu.exe'},
      'status': 'succeeded',
      'created_at': now - 60,
      'result': {'detail': 'suspended', 'recovered': true},
    },
  ],
};

final netIncident = {
  'id': 'i2',
  'device_id': 'd1',
  'kind': 'network',
  'status': 'open',
  'started_at': now - 900,
  'cause': 'suspicious_upload',
  'confidence': 0.88,
  'uncertain': false,
  'summary': 'This PC has been uploading about 3 MB/s for 2 minutes in the background.',
  'explanation': [],
  'recommendations': [],
  'commands': [],
  'evidence': {
    'network': {
      'kinds': ['upload'],
      'reasons': ['steady upload of 3.0 MB/s for 115 s'],
      'up_bps': 3.1e6,
      'down_bps': 2.4e5,
      'remote_ips': 1,
      'rx_pps': 210,
      'candidates': ['svc_update.pyw', 'OneDrive.exe'],
    },
  },
};

final normalIncident = {
  'id': 'i3',
  'device_id': 'd1',
  'kind': 'predicted',
  'status': 'resolved',
  'started_at': now - 86400,
  'ended_at': now - 86000,
  'cause': 'normal',
  'confidence': 0.41,
  'uncertain': true,
  'risk': 0.62,
  'summary': 'Memory pressure rose, then recovered.',
  'explanation': [],
  'recommendations': [],
  'commands': [],
  'evidence': {
    'attribution': {
      'resource': 'memory',
      'consumers': [
        {
          'name': 'chrome.exe',
          'count': 14,
          'private_mb': 3120,
          'tab': {'label': 'www.figma.com'},
        },
        {'name': 'MsMpEng.exe', 'private_mb': 410, 'what': 'Microsoft Defender antivirus'},
      ],
    },
  },
};

final posted = <String, Map<String, dynamic>>{};

http.Client fakeServer({int status = 200}) => MockClient((req) async {
  if (status != 200) return http.Response('{"detail": "Invalid or expired token"}', status);
  final p = req.url.path;
  if (req.method == 'POST' || req.method == 'PUT') {
    posted[p] = req.body.isEmpty ? {} : jsonDecode(req.body) as Map<String, dynamic>;
    return http.Response('{"ok": true}', p.endsWith('/commands') ? 201 : 200);
  }
  final Object? body = switch (p) {
    '/api/devices' => [device],
    '/api/devices/d1' => device,
    '/api/devices/d1/snapshots' => [
      for (var k = 0; k < 30; k++) {'ts': now - (29 - k) * 120, 'cpu_pct': 20 + k * 2.5, 'mem_pct': 60, 'risk': k / 30},
    ],
    '/api/devices/d1/commands' => cpuIncident['commands'],
    '/api/incidents' => [cpuIncident, netIncident, normalIncident],
    '/api/incidents/i1' => cpuIncident,
    '/api/incidents/i2' => netIncident,
    '/api/incidents/i3' => normalIncident,
    '/api/me' => {'id': 'u1', 'email': 'demo@example.com', 'name': 'Demo', 'email_alerts': true},
    '/api/config' => {'telegram': false, 'email': false, 'app_push': true, 'app_download': '/download/app'},
    _ => null,
  };
  return body == null ? http.Response('{"detail": "Not found"}', 404) : http.Response(jsonEncode(body), 200);
});

Future<void> show(WidgetTester tester, Widget w, {double width = 1080}) async {
  tester.view.physicalSize = Size(width, 2400);
  tester.view.devicePixelRatio = width >= 1080 ? 3 : 2;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(MaterialApp(home: Scaffold(body: w)));
  for (var i = 0; i < 5; i++) {
    await tester.pump(const Duration(milliseconds: 50));
  }
}

Future<void> scrollTo(WidgetTester tester, Finder f) =>
    tester.scrollUntilVisible(f, 300, scrollable: find.byType(Scrollable).first);

void main() {
  setUp(() {
    posted.clear();
    FlutterSecureStorage.setMockInitialValues({});
    Api.instance.useForTests(fakeServer());
  });

  testWidgets('devices tab lists the PC and its open incidents', (tester) async {
    await show(tester, DevicesTab(onAddDevice: () {}));
    expect(find.text('Open incidents'), findsOneWidget);
    expect(find.text('Laptop'), findsOneWidget);
    expect(find.text('97%'), findsOneWidget);
    expect(find.text('Runaway CPU process'), findsNothing); // subtitle includes more text
    expect(find.textContaining('Runaway CPU process'), findsWidgets);
    await tester.pumpWidget(const SizedBox()); // stop the refresh timer
  });

  for (final width in [1080.0, 640.0]) {
    testWidgets('device screen shows metrics, processes, network and paused programs (width $width)', (tester) async {
      await show(tester, const DeviceScreen('d1'), width: width);
      expect(find.text('stress_cpu.exe'), findsOneWidget);
      expect(find.textContaining('www.youtube.com (hidden tab)'), findsOneWidget);
      await scrollTo(tester, find.text('Paused by WinSight'));
      expect(find.text('svc_update.pyw'), findsOneWidget);
      expect(find.text('Resume'), findsOneWidget);
      await scrollTo(tester, find.text('Remove this device'));
      expect(tester.takeException(), isNull);
      await tester.pumpWidget(const SizedBox());
    });
  }

  testWidgets('action sheet needs confirmation and sends a tab action with the site', (tester) async {
    await show(tester, const DeviceScreen('d1'));
    await tester.tap(find.text('Act').at(1)); // chrome.exe, which has a tab
    await tester.pumpAndSettle();
    expect(find.text('Close the browser tab'), findsOneWidget);
    final send = find.widgetWithText(FilledButton, 'Send');
    expect(tester.widget<FilledButton>(send).onPressed, isNull); // not confirmed yet
    await tester.tap(find.text('I understand this changes a running program on my PC.'));
    await tester.pump();
    await tester.tap(send);
    await tester.pumpAndSettle();
    final body = posted['/api/devices/d1/commands']!;
    expect(body['action'], 'close_tab');
    expect(body['pid'], 4410);
    expect(body['tab_id'], 31);
    expect(body['site'], 'www.youtube.com');
    expect(body['confirm'], true);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('incident screen shows diagnosis, SHAP, evidence, actions and acknowledges', (tester) async {
    await show(tester, const IncidentScreen('i1'));
    expect(find.text('Runaway CPU process'), findsOneWidget);
    expect(find.text('94%'), findsOneWidget);
    expect(find.text('Expected impact in about 40 s'), findsOneWidget);
    await tester.tap(find.text('Acknowledge'));
    await tester.pump(const Duration(milliseconds: 100));
    expect(posted.containsKey('/api/incidents/i1/ack'), isTrue);
    await scrollTo(tester, find.text('Why the model thinks so'));
    expect(find.textContaining('CPU use (1 min) = 97.20', findRichText: true), findsOneWidget);
    await scrollTo(tester, find.textContaining('Take action on stress_cpu.exe'));
    expect(find.textContaining('recovered'), findsOneWidget);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('network incident lists candidate programs instead of naming one', (tester) async {
    await show(tester, const IncidentScreen('i2'));
    await scrollTo(tester, find.textContaining('most likely first: svc_update.pyw, OneDrive.exe'));
    expect(find.text('3.0 MB/s'), findsOneWidget);
    expect(find.text('Take action on'), findsNothing);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('"no known fault" incident shows where the load came from', (tester) async {
    await show(tester, const IncidentScreen('i3'));
    expect(find.textContaining('High memory use: www.figma.com in chrome.exe'), findsOneWidget);
    await scrollTo(tester, find.text('Where the load came from'));
    expect(find.text('Microsoft Defender antivirus'), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('incidents tab and settings render', (tester) async {
    await show(tester, const IncidentsTab());
    expect(find.text('Unusual network activity'), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
    await show(tester, SettingsTab(onSignOut: () {}));
    expect(find.text('Add a Windows PC'), findsOneWidget);
    await tester.enterText(find.byType(TextField).first, 'Office PC');
    await tester.tap(find.text('Get code'));
    await tester.pump(const Duration(milliseconds: 100));
    expect(posted['/api/devices/enroll-code'], {'device_name': 'Office PC'});
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('an expired session sends the user back to sign-in', (tester) async {
    var loggedOut = false;
    Api.instance.useForTests(fakeServer(status: 401));
    Api.instance.onLoggedOut = () => loggedOut = true;
    await show(tester, DevicesTab(onAddDevice: () {}));
    expect(loggedOut, isTrue);
    expect(find.text('Please sign in again'), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
  }, skip: false);

  test('labels match the dashboard', () {
    expect(rate(3.1e6), '3.0 MB/s');
    expect(rate(20480), '20 KB/s');
    expect(pct01(0.914), '91%');
    expect(causeText(normalIncident), 'High memory use: www.figma.com in chrome.exe, MsMpEng.exe');
    expect(causeText({'cause': 'normal', 'evidence': {}}), 'No known fault pattern');
    expect(ago(DateTime.now().millisecondsSinceEpoch / 1000 - 30), '30 s ago');
  });
}
