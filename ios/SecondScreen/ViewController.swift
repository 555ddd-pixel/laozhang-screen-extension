import UIKit

final class ViewController: UIViewController, RemoteClientDelegate, UITextFieldDelegate,
                            UIImagePickerControllerDelegate, UINavigationControllerDelegate {

    private let client = RemoteClient()
    private let screenView = ScreenView()

    // 顶部状态胶囊
    private let hud = UIStackView()
    private let hudDot = UIView()
    private let statusLabel = UILabel()
    private let statsLabel = UILabel()

    // 底部工具栏
    private let toolbarScroll = UIScrollView()
    private let toolbarStack = UIStackView()
    private var modButtons: [String: UIButton] = [:]
    private var kbButton: UIButton?

    // 连接面板
    private let panel = UIStackView()
    private let hostField = UITextField()
    private let tokenField = UITextField()

    // 同网自动发现（Bonjour）
    private let discovery = LANDiscovery()
    private let discoverStatus = UILabel()
    private let discoverStack = UIStackView()

    // 隐藏输入框
    private let kbField = RemoteTextField()
    private var kbVisible = false

    private var frameCount = 0
    private var fps = 0
    private var rttMs = -1
    private var statsTimer: Timer?
    private let defaults = UserDefaults.standard

    private let blue = UIColor(red: 0.145, green: 0.39, blue: 0.92, alpha: 1)
    private let green = UIColor(red: 0.13, green: 0.77, blue: 0.37, alpha: 1)
    private let amber = UIColor(red: 0.96, green: 0.62, blue: 0.04, alpha: 1)
    private let red = UIColor(red: 0.94, green: 0.27, blue: 0.27, alpha: 1)

    override var prefersStatusBarHidden: Bool { true }
    override var prefersHomeIndicatorAutoHidden: Bool { true }
    override var preferredScreenEdgesDeferringSystemGestures: UIRectEdge { .all }

    // MARK: - 生命周期

    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = .black

        buildScreen()
        buildHud()
        buildToolbar()
        buildPanel()
        buildHiddenField()

        client.delegate = self
        screenView.client = client

        let host = defaults.string(forKey: "ss_host") ?? ""
        let token = defaults.string(forKey: "ss_token") ?? ""
        hostField.text = host
        tokenField.text = token

        statsTimer = Timer.scheduledTimer(withTimeInterval: 1.0, repeats: true) { [weak self] _ in
            self?.tickStats()
        }

        if !host.isEmpty && !token.isEmpty {
            connect(host: host, token: token)
        } else {
            setHud("未连接", color: UIColor(white: 0.6, alpha: 1))
            screenView.statusText = "正在搜索同一网络中的电脑…\n也可以扫描电脑端二维码，或点「连接」手动输入"
            panel.isHidden = false
            startDiscovery(autoConnect: true)
        }
    }

    deinit {
        statsTimer?.invalidate()
        discovery.stop()
    }

    // MARK: - 界面搭建

    private func buildScreen() {
        screenView.frame = view.bounds
        screenView.autoresizingMask = [.flexibleWidth, .flexibleHeight]
        view.addSubview(screenView)
    }

    private func buildHud() {
        hud.axis = .horizontal
        hud.alignment = .center
        hud.spacing = 8
        hud.isLayoutMarginsRelativeArrangement = true
        hud.layoutMargins = UIEdgeInsets(top: 7, left: 14, bottom: 7, right: 14)
        hud.backgroundColor = UIColor(white: 0.06, alpha: 0.72)
        hud.layer.cornerRadius = 15
        hud.clipsToBounds = true
        hud.translatesAutoresizingMaskIntoConstraints = false

        hudDot.backgroundColor = green
        hudDot.layer.cornerRadius = 4
        hudDot.translatesAutoresizingMaskIntoConstraints = false
        NSLayoutConstraint.activate([
            hudDot.widthAnchor.constraint(equalToConstant: 8),
            hudDot.heightAnchor.constraint(equalToConstant: 8),
        ])

        statusLabel.text = "未连接"
        statusLabel.textColor = UIColor(white: 0.9, alpha: 1)
        statusLabel.font = .systemFont(ofSize: 12)

        statsLabel.textColor = UIColor(white: 0.62, alpha: 1)
        statsLabel.font = .monospacedDigitSystemFont(ofSize: 12, weight: .regular)

        hud.addArrangedSubview(hudDot)
        hud.addArrangedSubview(statusLabel)
        hud.addArrangedSubview(statsLabel)
        view.addSubview(hud)

        NSLayoutConstraint.activate([
            hud.centerXAnchor.constraint(equalTo: view.centerXAnchor),
            hud.topAnchor.constraint(equalTo: view.safeAreaLayoutGuide.topAnchor, constant: 8),
        ])
    }

    private func makeButton(_ title: String, _ action: @escaping () -> Void) -> UIButton {
        let b = UIButton(type: .system)
        b.setTitle(title, for: .normal)
        b.setTitleColor(UIColor(white: 0.9, alpha: 1), for: .normal)
        b.titleLabel?.font = .systemFont(ofSize: 14, weight: .medium)
        b.backgroundColor = UIColor(white: 1, alpha: 0.13)
        b.layer.cornerRadius = 11
        b.layer.borderWidth = 1
        b.layer.borderColor = UIColor(white: 1, alpha: 0.2).cgColor
        b.contentEdgeInsets = UIEdgeInsets(top: 0, left: 14, bottom: 0, right: 14)
        b.translatesAutoresizingMaskIntoConstraints = false
        NSLayoutConstraint.activate([
            b.heightAnchor.constraint(equalToConstant: 44),
            b.widthAnchor.constraint(greaterThanOrEqualToConstant: 52),
        ])
        b.addAction(UIAction { _ in action() }, for: .touchUpInside)
        return b
    }

    private func buildToolbar() {
        toolbarScroll.showsHorizontalScrollIndicator = false
        toolbarScroll.clipsToBounds = false
        toolbarScroll.contentInsetAdjustmentBehavior = .never
        toolbarScroll.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(toolbarScroll)

        toolbarStack.axis = .horizontal
        toolbarStack.spacing = 6
        toolbarStack.alignment = .center
        toolbarStack.translatesAutoresizingMaskIntoConstraints = false
        toolbarScroll.addSubview(toolbarStack)

        toolbarStack.addArrangedSubview(makeButton("连接") { [weak self] in
            guard let self = self else { return }
            self.panel.isHidden = false
            if !self.client.connected { self.startDiscovery(autoConnect: false) }
        })
        toolbarStack.addArrangedSubview(makeButton("背景") { [weak self] in
            self?.showBgMenu()
        })
        let kb = makeButton("键盘") { [weak self] in
            guard let self = self else { return }
            self.toggleKeyboard(!self.kbVisible)
        }
        kbButton = kb
        toolbarStack.addArrangedSubview(kb)
        toolbarStack.addArrangedSubview(makeButton("右键") { [weak self] in
            self?.screenView.rightClickAtLast()
        })

        let mods: [(String, String)] = [("ctrl", "Ctrl"), ("alt", "Alt"), ("shift", "Shift")]
        for (name, title) in mods {
            let b = makeButton(title) { [weak self] in self?.toggleMod(name) }
            modButtons[name] = b
            toolbarStack.addArrangedSubview(b)
        }

        toolbarStack.addArrangedSubview(makeButton("Esc") { [weak self] in self?.client.keyTap("esc") })
        toolbarStack.addArrangedSubview(makeButton("Tab") { [weak self] in self?.client.keyTap("tab") })
        toolbarStack.addArrangedSubview(makeButton("Enter") { [weak self] in self?.client.keyTap("enter") })
        let dc = makeButton("断开") { [weak self] in self?.manualDisconnect() }
        dc.setTitleColor(UIColor(red: 0.99, green: 0.65, blue: 0.65, alpha: 1), for: .normal)
        toolbarStack.addArrangedSubview(dc)

        let minWidth = toolbarStack.widthAnchor.constraint(
            greaterThanOrEqualTo: toolbarScroll.frameLayoutGuide.widthAnchor, constant: -16)
        minWidth.priority = UILayoutPriority(999)

        NSLayoutConstraint.activate([
            toolbarScroll.leadingAnchor.constraint(equalTo: view.leadingAnchor),
            toolbarScroll.trailingAnchor.constraint(equalTo: view.trailingAnchor),
            toolbarScroll.bottomAnchor.constraint(equalTo: view.safeAreaLayoutGuide.bottomAnchor, constant: -8),
            toolbarScroll.heightAnchor.constraint(equalToConstant: 54),

            toolbarStack.leadingAnchor.constraint(equalTo: toolbarScroll.contentLayoutGuide.leadingAnchor, constant: 8),
            toolbarStack.trailingAnchor.constraint(equalTo: toolbarScroll.contentLayoutGuide.trailingAnchor, constant: -8),
            toolbarStack.topAnchor.constraint(equalTo: toolbarScroll.contentLayoutGuide.topAnchor, constant: 5),
            toolbarStack.bottomAnchor.constraint(equalTo: toolbarScroll.contentLayoutGuide.bottomAnchor, constant: -5),
            minWidth,
        ])
    }

    private func configureField(_ f: UITextField, placeholder: String,
                                keyboard: UIKeyboardType, capitalize: UITextAutocapitalizationType) {
        f.backgroundColor = UIColor(red: 0.043, green: 0.05, blue: 0.067, alpha: 1)
        f.textColor = UIColor(white: 0.95, alpha: 1)
        f.font = .systemFont(ofSize: 16)
        f.attributedPlaceholder = NSAttributedString(
            string: placeholder,
            attributes: [.foregroundColor: UIColor(white: 0.42, alpha: 1)])
        f.keyboardType = keyboard
        f.autocapitalizationType = capitalize
        f.autocorrectionType = .no
        f.layer.cornerRadius = 12
        f.layer.borderWidth = 1
        f.layer.borderColor = UIColor(white: 1, alpha: 0.14).cgColor
        f.leftView = UIView(frame: CGRect(x: 0, y: 0, width: 12, height: 1))
        f.leftViewMode = .always
        f.rightView = UIView(frame: CGRect(x: 0, y: 0, width: 12, height: 1))
        f.rightViewMode = .always
        f.translatesAutoresizingMaskIntoConstraints = false
        f.heightAnchor.constraint(equalToConstant: 46).isActive = true
    }

    private func makePanelButton(_ title: String) -> UIButton {
        let b = UIButton(type: .system)
        b.setTitle(title, for: .normal)
        b.setTitleColor(UIColor(white: 0.9, alpha: 1), for: .normal)
        b.titleLabel?.font = .systemFont(ofSize: 15)
        b.backgroundColor = .clear
        b.layer.cornerRadius = 12
        b.layer.borderWidth = 1
        b.layer.borderColor = UIColor(white: 1, alpha: 0.2).cgColor
        b.translatesAutoresizingMaskIntoConstraints = false
        b.heightAnchor.constraint(equalToConstant: 44).isActive = true
        return b
    }

    private func buildPanel() {
        panel.axis = .vertical
        panel.spacing = 10
        panel.alignment = .fill
        panel.isLayoutMarginsRelativeArrangement = true
        panel.layoutMargins = UIEdgeInsets(top: 20, left: 20, bottom: 14, right: 20)
        panel.backgroundColor = UIColor(red: 0.07, green: 0.08, blue: 0.10, alpha: 0.8)
        panel.layer.cornerRadius = 20
        panel.layer.borderWidth = 1
        panel.layer.borderColor = UIColor(white: 1, alpha: 0.1).cgColor
        panel.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(panel)

        let title = UILabel()
        title.text = "连接电脑"
        title.textColor = UIColor(white: 0.95, alpha: 1)
        title.font = .systemFont(ofSize: 18, weight: .bold)
        panel.addArrangedSubview(title)

        let sub = UILabel()
        sub.text = "填电脑端窗口显示的地址和口令，或直接扫二维码"
        sub.textColor = UIColor(white: 0.62, alpha: 1)
        sub.font = .systemFont(ofSize: 11)
        sub.numberOfLines = 0
        panel.addArrangedSubview(sub)

        let discoverBtn = makePanelButton("搜索同一网络中的电脑")
        discoverBtn.addAction(UIAction { [weak self] _ in
            self?.startDiscovery(autoConnect: false)
        }, for: .touchUpInside)
        panel.addArrangedSubview(discoverBtn)

        discoverStatus.font = .systemFont(ofSize: 11)
        discoverStatus.textColor = UIColor(white: 0.62, alpha: 1)
        discoverStatus.numberOfLines = 0
        discoverStatus.text = ""
        panel.addArrangedSubview(discoverStatus)

        discoverStack.axis = .vertical
        discoverStack.spacing = 4
        discoverStack.alignment = .fill
        panel.addArrangedSubview(discoverStack)

        configureField(hostField, placeholder: "电脑地址，如 192.168.1.5:9471",
                       keyboard: .URL, capitalize: .none)
        hostField.returnKeyType = .next
        hostField.delegate = self
        panel.addArrangedSubview(hostField)

        configureField(tokenField, placeholder: "连接口令（6 位）",
                       keyboard: .asciiCapable, capitalize: .allCharacters)
        tokenField.returnKeyType = .done
        tokenField.delegate = self
        panel.addArrangedSubview(tokenField)
        panel.setCustomSpacing(14, after: tokenField)

        let connectBtn = UIButton(type: .system)
        connectBtn.setTitle("连接", for: .normal)
        connectBtn.setTitleColor(.white, for: .normal)
        connectBtn.titleLabel?.font = .systemFont(ofSize: 16, weight: .bold)
        connectBtn.backgroundColor = blue
        connectBtn.layer.cornerRadius = 12
        connectBtn.translatesAutoresizingMaskIntoConstraints = false
        connectBtn.heightAnchor.constraint(equalToConstant: 46).isActive = true
        connectBtn.addAction(UIAction { [weak self] _ in self?.connectFromFields() }, for: .touchUpInside)
        panel.addArrangedSubview(connectBtn)

        let scanBtn = makePanelButton("扫码连接")
        scanBtn.addAction(UIAction { [weak self] _ in self?.openScanner() }, for: .touchUpInside)
        panel.addArrangedSubview(scanBtn)

        let bottomRow = UIStackView()
        bottomRow.axis = .horizontal
        bottomRow.spacing = 8
        bottomRow.distribution = .fillEqually

        let helpBtn = UIButton(type: .system)
        helpBtn.setTitle("使用说明", for: .normal)
        helpBtn.setTitleColor(UIColor(red: 0.58, green: 0.77, blue: 0.99, alpha: 1), for: .normal)
        helpBtn.titleLabel?.font = .systemFont(ofSize: 14)
        helpBtn.addAction(UIAction { [weak self] _ in self?.showGuide() }, for: .touchUpInside)
        bottomRow.addArrangedSubview(helpBtn)

        let closeBtn = UIButton(type: .system)
        closeBtn.setTitle("关闭", for: .normal)
        closeBtn.setTitleColor(UIColor(white: 0.62, alpha: 1), for: .normal)
        closeBtn.titleLabel?.font = .systemFont(ofSize: 14)
        closeBtn.addAction(UIAction { [weak self] _ in
            self?.view.endEditing(true)
            self?.panel.isHidden = true
        }, for: .touchUpInside)
        bottomRow.addArrangedSubview(closeBtn)
        bottomRow.translatesAutoresizingMaskIntoConstraints = false
        bottomRow.heightAnchor.constraint(equalToConstant: 36).isActive = true
        panel.addArrangedSubview(bottomRow)

        NSLayoutConstraint.activate([
            panel.centerXAnchor.constraint(equalTo: view.centerXAnchor),
            panel.centerYAnchor.constraint(equalTo: view.centerYAnchor),
            panel.widthAnchor.constraint(equalToConstant: 300),
        ])
        panel.isHidden = true
    }

    private func showGuide() {
        let msg = """
        【同一 Wi-Fi：手机扫码连接】
        1. 电脑端打开「老张的屏幕拓展工具」并保持窗口运行（窗口显示连接地址，口令见窗口 / 控制台右上角）。
        2. 手机与电脑连同一个 Wi-Fi。
        3. 点「扫码连接」扫电脑窗口或控制台「连接手机」页的二维码；也可填地址与口令后点「连接」。
        4. 连上后触控操作电脑鼠标；工具栏可发键盘、右键和 Ctrl/Alt/Shift/Esc/Tab/Enter；点「背景」可换背景图。

        【不在同一 Wi-Fi：外网远程控制】
        1. 在电脑窗口左侧边栏或控制台「远程访问」点开启（推荐保持「自动」，优先 Cloudflare 隧道）。
        2. 点「扫码连接」扫电脑上显示的「远程访问」二维码，并确认手机可访问外网。
        3. 用完后回电脑端点「关闭远程访问」；远程地址含口令，请勿外传。

        【常见问题】
        · 扫码 / 连接失败：确认同一 Wi-Fi、电脑防火墙允许程序；或点「搜索同一网络中的电脑」。
        · 口令错误：看电脑窗口 / 控制台右上角的 6 位口令（不区分大小写）。
        · 画面卡顿：电脑控制台「画面与性能」调低输出宽度 / 帧率 / 画质。
        · 断线：会自动回到连接面板，重新扫码或点「连接」即可。
        """
        let alert = UIAlertController(title: "使用说明", message: msg, preferredStyle: .alert)
        alert.addAction(UIAlertAction(title: "我知道了", style: .default))
        present(alert, animated: true)
    }

    private func buildHiddenField() {
        kbField.frame = CGRect(x: 0, y: 0, width: 1, height: 1)
        kbField.alpha = 0.02
        kbField.backgroundColor = .clear
        kbField.textColor = .clear
        kbField.tintColor = .clear
        kbField.autocorrectionType = .no
        kbField.autocapitalizationType = .none
        kbField.spellCheckingType = .no
        kbField.delegate = self
        kbField.addTarget(self, action: #selector(kbChanged), for: .editingChanged)
        kbField.onBackspace = { [weak self] in self?.client.keyTap("backspace") }
        view.addSubview(kbField)
    }

    @objc private func kbChanged() {
        if kbField.markedTextRange != nil { return }   // 输入法组合中（拼音未上屏）不发送
        let t = kbField.text ?? ""
        if !t.isEmpty {
            client.text(t)
            kbField.text = ""
        }
    }

    // MARK: - 输入代理

    func textFieldDidBeginEditing(_ textField: UITextField) {
        guard textField === kbField else { return }
        kbVisible = true
        kbButton?.backgroundColor = blue
    }

    func textFieldDidEndEditing(_ textField: UITextField) {
        guard textField === kbField else { return }
        kbVisible = false
        kbButton?.backgroundColor = UIColor(white: 1, alpha: 0.13)
    }

    func textFieldShouldReturn(_ textField: UITextField) -> Bool {
        if textField === kbField {
            client.keyTap("enter")
            return false
        }
        if textField === hostField {
            tokenField.becomeFirstResponder()
            return false
        }
        if textField === tokenField {
            textField.resignFirstResponder()
            connectFromFields()
            return false
        }
        return true
    }

    // MARK: - 连接逻辑

    private func connectFromFields() {
        let host = (hostField.text ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let token = (tokenField.text ?? "").trimmingCharacters(in: .whitespacesAndNewlines).uppercased()
        if token.isEmpty {
            toast("请输入连接口令")
            return
        }
        if host.isEmpty {
            toast("请输入电脑地址")
            return
        }
        tokenField.text = token
        panel.isHidden = true
        view.endEditing(true)
        connect(host: host, token: token)
    }

    private func connect(host: String, token: String) {
        var h = host.trimmingCharacters(in: .whitespacesAndNewlines)
        var port = 9471
        for p in ["http://", "https://", "ws://", "wss://"] {
            if h.hasPrefix(p) { h.removeFirst(p.count) }
        }
        while h.hasSuffix("/") { h.removeLast() }
        if let colon = h.lastIndex(of: ":"), let p = Int(h[h.index(after: colon)...]) {
            port = p
            h = String(h[..<colon])
        }
        defaults.set(host, forKey: "ss_host")
        defaults.set(token, forKey: "ss_token")
        resetModButtons()
        rttMs = -1
        setHud("连接中…", color: amber)
        screenView.statusText = "正在连接 \(h):\(port) …"
        let maxFps = UIScreen.main.maximumFramesPerSecond
        let devName = UIDevice.current.name
        client.connect(host: h, port: port, token: token, maxFps: maxFps, deviceName: devName)
    }

    // MARK: - 同网自动发现

    private func startDiscovery(autoConnect: Bool) {
        discoverStack.arrangedSubviews.forEach { $0.removeFromSuperview() }
        discoverStatus.text = "正在搜索同一 Wi-Fi 下的电脑…"
        discovery.start(timeout: 8, onUpdate: { [weak self] list in
            self?.renderDiscovered(list, autoConnect: autoConnect)
        }, onFinish: { [weak self] list in
            if list.isEmpty {
                self?.discoverStatus.text = "未发现电脑：请确认电脑端已启动、同一 Wi-Fi、已允许本地网络权限"
            }
        })
    }

    private func renderDiscovered(_ list: [LANDiscovery.Device], autoConnect: Bool) {
        guard !list.isEmpty else { return }
        let withToken = list.filter { !$0.token.isEmpty }
        if autoConnect && !withToken.isEmpty && !client.connected {
            let d = withToken[0]
            discoverStatus.text = "已发现「\(d.name)」，正在自动连接…"
            let hostText = d.port == 9471 ? d.host : "\(d.host):\(d.port)"
            hostField.text = hostText
            tokenField.text = d.token
            discovery.stop()
            panel.isHidden = true
            connect(host: hostText, token: d.token)
            return
        }
        discoverStatus.text = "发现 \(list.count) 台电脑，点一下即可连接"
        discoverStack.arrangedSubviews.forEach { $0.removeFromSuperview() }
        for d in list.prefix(3) {
            let b = UIButton(type: .system)
            let mark = d.token.isEmpty ? "○ " : "● "
            b.setTitle("\(mark)\(d.name)  \(d.host):\(d.port)", for: .normal)
            b.setTitleColor(UIColor(white: 0.9, alpha: 1), for: .normal)
            b.titleLabel?.font = .systemFont(ofSize: 13)
            b.contentHorizontalAlignment = .left
            b.backgroundColor = UIColor(white: 1, alpha: 0.08)
            b.layer.cornerRadius = 9
            b.contentEdgeInsets = UIEdgeInsets(top: 6, left: 10, bottom: 6, right: 10)
            b.addAction(UIAction { [weak self] _ in
                guard let self = self else { return }
                let hostText = d.port == 9471 ? d.host : "\(d.host):\(d.port)"
                self.hostField.text = hostText
                if d.token.isEmpty {
                    self.discoverStatus.text = "该电脑未开启免扫码，请扫码或手动输入口令"
                    self.toast("该电脑未开启免扫码，请在电脑控制台开启或扫码")
                } else {
                    self.tokenField.text = d.token
                    self.discovery.stop()
                    self.panel.isHidden = true
                    self.view.endEditing(true)
                    self.connect(host: hostText, token: d.token)
                }
            }, for: .touchUpInside)
            discoverStack.addArrangedSubview(b)
            b.heightAnchor.constraint(equalToConstant: 36).isActive = true
        }
    }

    private func resetModButtons() {
        for (name, b) in modButtons {
            b.isSelected = false
            b.backgroundColor = UIColor(white: 1, alpha: 0.13)
            b.layer.borderColor = UIColor(white: 1, alpha: 0.2).cgColor
            b.setTitleColor(UIColor(white: 0.9, alpha: 1), for: .normal)
            client.mod(name, down: false)
        }
    }

    private func toggleMod(_ name: String) {
        guard let b = modButtons[name] else { return }
        let down = !b.isSelected
        b.isSelected = down
        b.backgroundColor = down ? blue : UIColor(white: 1, alpha: 0.13)
        b.layer.borderColor = (down ? UIColor(red: 0.23, green: 0.51, blue: 0.96, alpha: 1)
                                    : UIColor(white: 1, alpha: 0.2)).cgColor
        b.setTitleColor(down ? .white : UIColor(white: 0.9, alpha: 1), for: .normal)
        client.mod(name, down: down)
    }

    private func toggleKeyboard(_ show: Bool) {
        if show {
            kbField.text = ""
            kbField.becomeFirstResponder()
        } else {
            kbField.resignFirstResponder()
        }
    }

    private func manualDisconnect() {
        toggleKeyboard(false)
        client.disconnect()
        setHud("已断开", color: amber)
        screenView.clearFrame()
        screenView.statusText = "已断开\n点「连接」重新连接或扫码"
        screenView.resetInput()
        panel.isHidden = false
    }

    private func openScanner() {
        let vc = QRScannerViewController()
        vc.modalPresentationStyle = .fullScreen
        vc.onCode = { [weak self] code in
            self?.handleScanned(code)
        }
        present(vc, animated: true)
    }

    private func handleScanned(_ raw: String) {
        let text = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let comps = URLComponents(string: text), let host = comps.host, !host.isEmpty else {
            toast("不是屏幕拓展二维码")
            return
        }
        let port = comps.port ?? 9471
        let token = (comps.queryItems?.first(where: { $0.name == "token" })?.value ?? "").uppercased()
        if token.isEmpty {
            toast("二维码缺少口令")
            return
        }
        let hostText = port == 9471 ? host : "\(host):\(port)"
        hostField.text = hostText
        tokenField.text = token
        panel.isHidden = true
        connect(host: hostText, token: token)
    }

    // MARK: - 背景图（相册选图 / GIF 动图，恢复默认）

    private func showBgMenu() {
        let sheet = UIAlertController(title: "背景图", message: nil, preferredStyle: .actionSheet)
        sheet.addAction(UIAlertAction(title: "从相册选择图片 / 动图（GIF）", style: .default) { [weak self] _ in
            self?.openBgPicker()
        })
        sheet.addAction(UIAlertAction(title: "恢复默认背景", style: .default) { [weak self] _ in
            guard let self = self else { return }
            Backgrounds.reset()
            self.screenView.reloadBackground()
            self.toast("已恢复默认背景")
        })
        sheet.addAction(UIAlertAction(title: "取消", style: .cancel, handler: nil))
        if let pop = sheet.popoverPresentationController {
            pop.sourceView = view
            pop.sourceRect = CGRect(x: view.bounds.midX, y: view.bounds.midY, width: 1, height: 1)
            pop.permittedArrowDirections = []
        }
        present(sheet, animated: true)
    }

    private func openBgPicker() {
        guard UIImagePickerController.isSourceTypeAvailable(.photoLibrary) else {
            toast("当前设备相册不可用")
            return
        }
        let picker = UIImagePickerController()
        picker.sourceType = .photoLibrary
        picker.mediaTypes = ["public.image"]
        picker.delegate = self
        picker.modalPresentationStyle = .fullScreen
        present(picker, animated: true)
    }

    func imagePickerController(_ picker: UIImagePickerController,
                               didFinishPickingMediaWithInfo info: [UIImagePickerController.InfoKey: Any]) {
        picker.dismiss(animated: true) { [weak self] in
            guard let self = self else { return }
            var data: Data?
            if let url = info[.imageURL] as? URL {
                data = try? Data(contentsOf: url)
            }
            if data == nil, let img = info[.originalImage] as? UIImage {
                data = Backgrounds.encode(img)
            }
            guard let d = data, Backgrounds.save(data: d) else {
                self.toast("保存背景失败：文件过大或格式不支持")
                return
            }
            self.screenView.reloadBackground()
            let anim = Backgrounds.decode(d)?.isAnimated ?? false
            self.toast(anim ? "已更换背景（动图）" : "已更换背景")
        }
    }

    func imagePickerControllerDidCancel(_ picker: UIImagePickerController) {
        picker.dismiss(animated: true)
    }

    // MARK: - 状态

    private func setHud(_ text: String, color: UIColor) {
        statusLabel.text = text
        hudDot.backgroundColor = color
    }

    private func tickStats() {
        fps = frameCount
        frameCount = 0
        if client.connected {
            statsLabel.text = rttMs >= 0 ? "\(fps) fps  \(rttMs)ms" : "\(fps) fps"
        } else {
            statsLabel.text = ""
        }
    }

    private func toast(_ msg: String) {
        let alert = UIAlertController(title: nil, message: msg, preferredStyle: .alert)
        present(alert, animated: true)
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.2) { [weak alert] in
            alert?.dismiss(animated: true)
        }
    }

    // MARK: - RemoteClientDelegate

    func remoteClient(_ client: RemoteClient, didChangeState state: RemoteClient.State, detail: String) {
        switch state {
        case .connecting:
            setHud("连接中…", color: amber)
            screenView.statusText = "正在连接…\n\(detail)"
        case .connected:
            setHud("已连接", color: green)
            screenView.statusText = ""
            discovery.stop()
        case .disconnected:
            setHud("已断开", color: amber)
            screenView.clearFrame()
            screenView.statusText = "连接已断开\n点「连接」重新连接，或扫码重连"
            screenView.resetInput()
            panel.isHidden = false
        case .failed:
            setHud("失败：\(detail)", color: red)
            screenView.statusText = "连接失败：\(detail)\n点「连接」重试，或扫描二维码"
            screenView.clearFrame()
            screenView.resetInput()
            panel.isHidden = false
        }
    }

    func remoteClient(_ client: RemoteClient, didReceiveFrame data: Data) {
        frameCount += 1
        screenView.submitFrame(data)
    }

    func remoteClient(_ client: RemoteClient, didReceiveMeta width: Int, height: Int, inputEnabled: Bool) {
        screenView.inputEnabled = inputEnabled
    }

    func remoteClient(_ client: RemoteClient, didMeasureRtt ms: Int) {
        rttMs = ms
    }
}
