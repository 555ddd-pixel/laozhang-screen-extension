package com.secondscreen

import android.content.Context
import android.net.wifi.WifiManager
import android.os.Handler
import android.os.Looper
import org.json.JSONObject
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.NetworkInterface
import java.net.SocketTimeoutException
import java.util.concurrent.atomic.AtomicBoolean

data class DiscoveredPc(
    val name: String,
    val host: String,
    val port: Int,
    val token: String,
    val ver: String,
    val lastSeen: Long
)

/**
 * 同一局域网自动发现（UDP 9472）。
 *  - 监听电脑端每 2 秒广播的 announce，同时主动广播 discover 探测
 *  - 解析出电脑地址、端口、口令（电脑端开启“免扫码”时）
 */
class DiscoveryManager(context: Context, private val onUpdate: (List<DiscoveredPc>) -> Unit) {

    private val appContext = context.applicationContext
    private val main = Handler(Looper.getMainLooper())
    private val running = AtomicBoolean(false)
    @Volatile
    private var socket: DatagramSocket? = null
    private var thread: Thread? = null
    private val devices = LinkedHashMap<String, DiscoveredPc>()

    companion object {
        const val PORT = 9472
    }

    fun start(durationMs: Long = 8000) {
        if (!running.compareAndSet(false, true)) return
        synchronized(devices) { devices.clear() }
        thread = Thread({ loop(durationMs) }, "lan-discovery").apply {
            isDaemon = true
            start()
        }
    }

    fun stop() {
        running.set(false)
        try {
            socket?.close()
        } catch (_: Throwable) {
        }
        socket = null
    }

    private fun snapshot(): List<DiscoveredPc> = synchronized(devices) {
        devices.values.sortedByDescending { it.lastSeen }
    }

    private fun loop(durationMs: Long) {
        val sock = try {
            DatagramSocket(null).apply {
                reuseAddress = true
                broadcast = true
                soTimeout = 500
                bind(InetSocketAddress(PORT))
            }
        } catch (_: Throwable) {
            running.set(false)
            return
        }
        socket = sock
        val deadline = System.currentTimeMillis() + durationMs
        val probe = JSONObject()
            .put("app", "second-screen")
            .put("t", "discover")
            .put("ver", 1)
            .toString().toByteArray(Charsets.UTF_8)
        val targets = broadcastAddresses()
        var lastProbe = 0L
        try {
            while (running.get() && System.currentTimeMillis() < deadline) {
                val now = System.currentTimeMillis()
                if (now - lastProbe >= 500) {
                    lastProbe = now
                    for (addr in targets) {
                        try {
                            sock.send(DatagramPacket(probe, probe.size, addr, PORT))
                        } catch (_: Throwable) {
                        }
                    }
                }
                val buf = ByteArray(2048)
                val pkt = DatagramPacket(buf, buf.size)
                try {
                    sock.receive(pkt)
                } catch (_: SocketTimeoutException) {
                    continue
                } catch (_: Throwable) {
                    if (!running.get()) break
                    continue
                }
                val text = String(pkt.data, 0, pkt.length, Charsets.UTF_8)
                val o = try {
                    JSONObject(text)
                } catch (_: Throwable) {
                    continue
                }
                if (o.optString("app") != "second-screen" || o.optString("t") != "announce") continue
                val host = pkt.address?.hostAddress ?: continue
                val port = o.optInt("port", 9471)
                val token = if (o.optBoolean("pair", false)) o.optString("token", "").uppercase() else ""
                val item = DiscoveredPc(
                    name = o.optString("name", host),
                    host = host,
                    port = port,
                    token = token,
                    ver = o.optString("ver", ""),
                    lastSeen = now
                )
                synchronized(devices) { devices["$host:$port"] = item }
                val snap = snapshot()
                main.post { onUpdate(snap) }
            }
        } finally {
            try {
                sock.close()
            } catch (_: Throwable) {
            }
            running.set(false)
        }
    }

    private fun broadcastAddresses(): List<InetAddress> {
        val out = LinkedHashSet<InetAddress>()
        try {
            val ifaces = NetworkInterface.getNetworkInterfaces()
            for (ni in ifaces) {
                if (!ni.isUp || ni.isLoopback) continue
                for (ia in ni.interfaceAddresses) {
                    ia.broadcast?.let { out.add(it) }
                }
            }
        } catch (_: Throwable) {
        }
        try {
            out.add(InetAddress.getByName("255.255.255.255"))
        } catch (_: Throwable) {
        }
        // 兜底：部分设备枚举不到接口广播地址时，用本机 IP 推一个 /24 广播地址
        try {
            val wifi = appContext.getSystemService(Context.WIFI_SERVICE) as? WifiManager
            val ip = wifi?.connectionInfo?.ipAddress
            if (ip != null && ip != 0) {
                val a = byteArrayOf(
                    (ip and 0xFF).toByte(),
                    ((ip shr 8) and 0xFF).toByte(),
                    ((ip shr 16) and 0xFF).toByte(),
                    ((ip shr 24) and 0xFF).toByte()
                )
                val b = InetAddress.getByAddress(byteArrayOf(a[0], a[1], a[2], 255.toByte()))
                out.add(b)
            }
        } catch (_: Throwable) {
        }
        return out.toList()
    }
}
