import Foundation

protocol RemoteClientDelegate: AnyObject {
    func remoteClient(_ client: RemoteClient, didChangeState state: RemoteClient.State, detail: String)
    func remoteClient(_ client: RemoteClient, didReceiveFrame data: Data)
    func remoteClient(_ client: RemoteClient, didReceiveMeta width: Int, height: Int, inputEnabled: Bool)
    func remoteClient(_ client: RemoteClient, didMeasureRtt ms: Int)
}

/// WebSocket 客户端（URLSessionWebSocketTask），协议与电脑端 server.py 一致
final class RemoteClient: NSObject, URLSessionWebSocketDelegate {

    enum State {
        case connecting, connected, disconnected, failed
    }

    weak var delegate: RemoteClientDelegate?

    private var session: URLSession!
    private var task: URLSessionWebSocketTask?
    private var pingTimer: Timer?
    private(set) var connected = false
    private var deviceMaxFps = 0
    private var deviceName = "iOS"

    override init() {
        super.init()
        let cfg = URLSessionConfiguration.default
        cfg.timeoutIntervalForRequest = 6
        cfg.timeoutIntervalForResource = 0
        cfg.waitsForConnectivity = false
        let queue = OperationQueue()
        queue.maxConcurrentOperationCount = 1
        session = URLSession(configuration: cfg, delegate: self, delegateQueue: queue)
    }

    // MARK: - 连接管理

    func connect(host: String, port: Int, token: String, maxFps: Int = 0, deviceName: String = "iOS") {
        disconnect()
        self.deviceMaxFps = maxFps
        self.deviceName = deviceName
        guard let url = RemoteClient.buildURL(host: host, port: port, token: token) else {
            notifyState(.failed, "地址无效")
            return
        }
        notifyState(.connecting, url.absoluteString)
        let t = session.webSocketTask(with: url)
        t.maximumMessageSize = 8 * 1024 * 1024
        task = t
        t.resume()
        receiveLoop(t)
    }

    func disconnect() {
        pingTimer?.invalidate()
        pingTimer = nil
        connected = false
        task?.cancel(with: .normalClosure, reason: nil)
        task = nil
    }

    private func receiveLoop(_ t: URLSessionWebSocketTask) {
        t.receive { [weak self] result in
            guard let self = self, self.task === t else { return }
            switch result {
            case .failure(let error):
                self.connected = false
                self.pingTimer?.invalidate()
                let ns = error as NSError
                var detail = ns.localizedDescription
                if ns.code == 403 { detail = "口令错误（403）" }
                self.notifyState(.failed, detail)
            case .success(let message):
                switch message {
                case .data(let d):
                    self.delegate?.remoteClient(self, didReceiveFrame: d)
                case .string(let s):
                    self.handleText(s)
                @unknown default:
                    break
                }
                self.receiveLoop(t)
            }
        }
    }

    private func handleText(_ text: String) {
        guard let data = text.data(using: .utf8),
              let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let type = obj["t"] as? String else { return }
        switch type {
        case "meta":
            let w = obj["w"] as? Int ?? 0
            let h = obj["h"] as? Int ?? 0
            let input = obj["input"] as? Bool ?? true
            DispatchQueue.main.async {
                self.delegate?.remoteClient(self, didReceiveMeta: w, height: h, inputEnabled: input)
            }
        case "pong":
            if let ts = obj["ts"] as? Double {
                let now = Date().timeIntervalSince1970 * 1000.0
                let rtt = max(0, Int(now - ts))
                DispatchQueue.main.async {
                    self.delegate?.remoteClient(self, didMeasureRtt: rtt)
                }
            }
        default:
            break
        }
    }

    private func notifyState(_ state: State, _ detail: String) {
        DispatchQueue.main.async {
            self.delegate?.remoteClient(self, didChangeState: state, detail: detail)
        }
    }

    // MARK: - URLSessionWebSocketDelegate

    func urlSession(_ session: URLSession, webSocketTask: URLSessionWebSocketTask,
                    didOpenWithProtocol protocol: String?) {
        connected = true
        notifyState(.connected, "")
        startPing()
        // 上报设备刷新率上限，电脑端自动帧率取 min(屏幕刷新率, 设备上限)
        send(["t": "hello", "maxFps": deviceMaxFps, "device": deviceName])
    }

    func urlSession(_ session: URLSession, webSocketTask: URLSessionWebSocketTask,
                    didCloseWith closeCode: URLSessionWebSocketTask.CloseCode, reason: Data?) {
        connected = false
        pingTimer?.invalidate()
        notifyState(.disconnected, "连接已断开")
    }

    // MARK: - 心跳

    private func startPing() {
        pingTimer?.invalidate()
        DispatchQueue.main.async {
            self.pingTimer = Timer.scheduledTimer(withTimeInterval: 2.0, repeats: true) { [weak self] _ in
                guard let self = self, self.connected else { return }
                let ts = Date().timeIntervalSince1970 * 1000.0
                self.send(["t": "ping", "ts": ts])
            }
        }
    }

    // MARK: - 发送

    func send(_ obj: [String: Any]) {
        guard connected, let t = task,
              let data = try? JSONSerialization.data(withJSONObject: obj),
              let s = String(data: data, encoding: .utf8) else { return }
        t.send(.string(s)) { _ in }
    }

    func mouse(_ action: String, x: Float, y: Float, button: String = "left", delta: Float = 0) {
        send(["t": "m", "a": action, "x": Double(x), "y": Double(y), "b": button, "d": Double(delta)])
    }

    func keyTap(_ name: String) {
        send(["t": "k", "a": "tap", "k": name])
    }

    func mod(_ name: String, down: Bool) {
        send(["t": "mod", "name": name, "down": down])
    }

    func text(_ s: String) {
        if !s.isEmpty { send(["t": "text", "text": s]) }
    }

    // MARK: - URL

    static func buildURL(host: String, port: Int, token: String) -> URL? {
        var h = host.trimmingCharacters(in: .whitespacesAndNewlines)
        for prefix in ["http://", "https://", "ws://", "wss://"] {
            if h.hasPrefix(prefix) { h.removeFirst(prefix.count) }
        }
        while h.hasSuffix("/") { h.removeLast() }
        let hp = h.contains(":") ? h : "\(h):\(port)"
        let encoded = token.trimmingCharacters(in: .whitespacesAndNewlines)
            .uppercased().addingPercentEncoding(withAllowedCharacters: .alphanumerics) ?? token
        return URL(string: "ws://\(hp)/ws?token=\(encoded)")
    }
}
