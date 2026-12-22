import Foundation

/// 同一局域网自动发现（Bonjour / mDNS，浏览电脑端发布的 _secondscreen._tcp 服务）。
final class LANDiscovery: NSObject {

    struct Device {
        let name: String
        let host: String
        let port: Int
        let token: String
    }

    private var browser: NetServiceBrowser?
    private var services: [NetService] = []
    private var devices: [String: Device] = [:]
    private var onUpdate: (([Device]) -> Void)?
    private var onFinish: (([Device]) -> Void)?
    private var finishTimer: Timer?
    private var active = false

    func start(timeout: TimeInterval = 8,
               onUpdate: @escaping ([Device]) -> Void,
               onFinish: @escaping ([Device]) -> Void = { _ in }) {
        stop()
        self.onUpdate = onUpdate
        self.onFinish = onFinish
        devices = [:]
        services = []
        active = true
        let b = NetServiceBrowser()
        b.delegate = self
        browser = b
        b.searchForServices(ofType: "_secondscreen._tcp.", inDomain: "local.")
        finishTimer?.invalidate()
        finishTimer = Timer.scheduledTimer(withTimeInterval: timeout, repeats: false) { [weak self] _ in
            self?.finish()
        }
    }

    func stop() {
        finishTimer?.invalidate()
        finishTimer = nil
        active = false
        browser?.delegate = nil
        browser?.stop()
        browser = nil
        services.forEach { $0.stop(); $0.delegate = nil }
        services = []
        onUpdate = nil
        onFinish = nil
    }

    private func finish() {
        guard active else { return }
        active = false
        finishTimer?.invalidate()
        finishTimer = nil
        browser?.stop()
        onFinish?(snapshot())
    }

    private func snapshot() -> [Device] {
        Array(devices.values).sorted { $0.name < $1.name }
    }
}

extension LANDiscovery: NetServiceBrowserDelegate {
    func netServiceBrowser(_ browser: NetServiceBrowser, didFind service: NetService, moreComing: Bool) {
        services.append(service)
        service.delegate = self
        service.resolve(withTimeout: 3)
    }

    func netServiceBrowser(_ browser: NetServiceBrowser, didNotSearch errorDict: [String: NSNumber]) {
        finish()
    }

    func netServiceBrowserDidStopSearch(_ browser: NetServiceBrowser) {}
    func netServiceBrowser(_ browser: NetServiceBrowser, didRemove service: NetService, moreComing: Bool) {}
}

extension LANDiscovery: NetServiceDelegate {
    func netServiceDidResolveAddress(_ sender: NetService) {
        guard active else { return }
        let txt = NetService.dictionary(fromTXTRecord: sender.txtRecordData() ?? Data())
        let token = (txt["token"].flatMap { String(data: $0, encoding: .utf8) } ?? "").uppercased()

        var host = ""
        if let addrs = sender.addresses {
            for data in addrs {
                let ip = data.withUnsafeBytes { (raw: UnsafeRawBufferPointer) -> String? in
                    guard let base = raw.baseAddress else { return nil }
                    let sa = base.assumingMemoryBound(to: sockaddr.self)
                    guard sa.pointee.sa_family == sa_family_t(AF_INET) else { return nil }
                    let sin = base.assumingMemoryBound(to: sockaddr_in.self)
                    var addr = sin.pointee.sin_addr
                    var buf = [CChar](repeating: 0, count: Int(INET_ADDRSTRLEN))
                    let ok = withUnsafePointer(to: &addr) { ptr in
                        inet_ntop(AF_INET, ptr, &buf, socklen_t(INET_ADDRSTRLEN))
                    }
                    guard ok != nil else { return nil }
                    return String(cString: buf)
                }
                if let ip = ip, !ip.isEmpty {
                    host = ip
                    break
                }
            }
        }
        if host.isEmpty {
            host = (sender.hostName ?? "").trimmingCharacters(in: CharacterSet(charactersIn: "."))
        }
        if host.isEmpty { return }

        let port = sender.port > 0 ? sender.port : 9471
        devices["\(host):\(port)"] = Device(name: sender.name, host: host, port: port, token: token)
        onUpdate?(snapshot())
    }

    func netService(_ sender: NetService, didNotResolve errorDict: [String: NSNumber]) {
    }
}
