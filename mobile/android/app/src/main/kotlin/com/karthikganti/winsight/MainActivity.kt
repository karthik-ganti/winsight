package com.karthikganti.winsight

import android.app.NotificationChannel
import android.app.NotificationManager
import android.os.Build
import android.os.Bundle
import io.flutter.embedding.android.FlutterActivity

class MainActivity : FlutterActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // Incident alerts from the server (Firebase) use this channel: high importance so
        // they pop up on screen. Creating an existing channel again is a no-op.
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val channel = NotificationChannel(
                "incidents", "Incident alerts", NotificationManager.IMPORTANCE_HIGH
            ).apply { description = "Slowdowns, failures and unusual network activity on your PCs" }
            getSystemService(NotificationManager::class.java).createNotificationChannel(channel)
        }
    }
}
