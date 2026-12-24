// WinSight for Android: the phone companion of the WinSight dashboard.
import 'package:flutter/material.dart';

import 'api.dart';
import 'google.dart';
import 'push.dart';
import 'screens/devices.dart';
import 'screens/incident.dart';
import 'screens/incidents.dart';
import 'screens/login.dart';
import 'screens/settings.dart';
import 'widgets.dart';

final navigatorKey = GlobalKey<NavigatorState>();
final messengerKey = GlobalKey<ScaffoldMessengerState>();

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  await Api.instance.load();
  runApp(const WinSightApp());
  await Push.init(
    open: (id) => navigatorKey.currentState?.push(MaterialPageRoute(builder: (_) => IncidentScreen(id))),
    foreground: (title, body, id) => messengerKey.currentState?.showSnackBar(
      SnackBar(
        content: Text('$title\n$body'),
        duration: const Duration(seconds: 8),
        action: id == null
            ? null
            : SnackBarAction(
                label: 'View',
                onPressed: () => navigatorKey.currentState?.push(MaterialPageRoute(builder: (_) => IncidentScreen(id))),
              ),
      ),
    ),
  );
  if (Api.instance.signedIn) await Push.register();
}

class WinSightApp extends StatefulWidget {
  const WinSightApp({super.key});
  @override
  State<WinSightApp> createState() => _WinSightAppState();
}

class _WinSightAppState extends State<WinSightApp> {
  @override
  void initState() {
    super.initState();
    Api.instance.onLoggedOut = () {
      if (mounted) setState(() {});
      navigatorKey.currentState?.popUntil((r) => r.isFirst);
    };
  }

  Future<void> _signOut() async {
    await Push.unregister();
    await Api.instance.logout();
    await GoogleAuth.instance.signOut(); // the next Google sign-in shows the account picker again
    openIncidents.value = 0;
    if (mounted) setState(() {});
  }

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'WinSight',
      navigatorKey: navigatorKey,
      scaffoldMessengerKey: messengerKey,
      debugShowCheckedModeBanner: false,
      theme: winsightTheme(Brightness.light),
      darkTheme: winsightTheme(Brightness.dark),
      home: Api.instance.signedIn
          ? HomeScreen(onSignOut: _signOut)
          : LoginScreen(
              onSignedIn: () {
                setState(() {});
                Push.register();
              },
            ),
    );
  }
}

class HomeScreen extends StatefulWidget {
  const HomeScreen({super.key, required this.onSignOut});
  final VoidCallback onSignOut;
  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends State<HomeScreen> {
  int _tab = 0;

  @override
  Widget build(BuildContext context) {
    final k = Tokens.of(context);
    final tabs = [
      DevicesTab(onAddDevice: () => setState(() => _tab = 2)),
      const IncidentsTab(),
      SettingsTab(onSignOut: widget.onSignOut),
    ];
    return Scaffold(
      appBar: AppBar(
        titleSpacing: 16,
        title: Row(
          children: [
            Image.asset('assets/icon.png', height: 32),
            const SizedBox(width: 10),
            const Text('WinSight', style: TextStyle(fontWeight: FontWeight.w800, fontSize: 21, letterSpacing: -.3)),
          ],
        ),
      ),
      body: tabs[_tab],
      bottomNavigationBar: DecoratedBox(
        decoration: BoxDecoration(border: Border(top: BorderSide(color: k.line))),
        child: ValueListenableBuilder<int>(
          valueListenable: openIncidents,
          builder: (context, open, _) => NavigationBar(
            selectedIndex: _tab,
            onDestinationSelected: (i) => setState(() => _tab = i),
            destinations: [
              const NavigationDestination(
                icon: Icon(Icons.laptop_outlined),
                selectedIcon: Icon(Icons.laptop_rounded),
                label: 'Devices',
              ),
              NavigationDestination(
                icon: Badge(
                  isLabelVisible: open > 0,
                  label: Text('$open'),
                  backgroundColor: k.tone(Tone.bad).$3,
                  child: const Icon(Icons.notifications_none_rounded),
                ),
                selectedIcon: Badge(
                  isLabelVisible: open > 0,
                  label: Text('$open'),
                  backgroundColor: k.tone(Tone.bad).$3,
                  child: const Icon(Icons.notifications_rounded),
                ),
                label: 'Incidents',
              ),
              const NavigationDestination(icon: Icon(Icons.tune_rounded), label: 'Settings'),
            ],
          ),
        ),
      ),
    );
  }
}
