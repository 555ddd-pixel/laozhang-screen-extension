import UIKit

/// 画面渲染 + 触控采集：单指=左键拖动/点击，长按 0.52s=右键，双指=滚轮
final class ScreenView: UIView {

    var client: RemoteClient?
    var inputEnabled = true

    var statusText: String = "" {
        didSet { setNeedsDisplay() }
    }

    private var image: UIImage?
    private var pendingData: Data?
    private var decoding = false
    private var frameGen = 0
    private let decodeQueue = DispatchQueue(label: "jpeg.decode", qos: .userInitiated)
    private var displayRect: CGRect = .zero

    // 背景图（默认内置图 / 自定义图片或 GIF 动图）
    private var bgFrames: [UIImage] = []
    private var bgFrameIndex = 0
    private var bgDuration: TimeInterval = 0
    private var bgTimer: Timer?

    // 触控状态
    private var leftDown = false
    private var scrolling = false
    private var moved = false
    private var longFired = false
    private var lastX: Float = 0.5
    private var lastY: Float = 0.5
    private var downPoint: CGPoint = .zero
    private var longTimer: Timer?
    private var scrollLastY: CGFloat = 0
    private var scrollAcc: CGFloat = 0
    private var lastMoveAt: CFTimeInterval = 0

    override init(frame: CGRect) {
        super.init(frame: frame)
        backgroundColor = .black
        isMultipleTouchEnabled = true
        contentMode = .redraw
        reloadBackground()
    }

    required init?(coder: NSCoder) {
        fatalError("init(coder:) has not been implemented")
    }

    // MARK: - 背景图

    /// 重新载入背景（自定义优先，回退默认）。GIF 自动逐帧播放。
    func reloadBackground() {
        bgTimer?.invalidate()
        bgTimer = nil
        let asset = Backgrounds.load()
        bgFrames = asset?.frames ?? []
        bgDuration = asset?.duration ?? 0
        bgFrameIndex = 0
        startBgTimerIfNeeded()
        setNeedsDisplay()
    }

    private func startBgTimerIfNeeded() {
        guard bgFrames.count > 1, bgDuration > 0, bgTimer == nil, window != nil else { return }
        let step = max(bgDuration / Double(bgFrames.count), 0.02)
        bgTimer = Timer.scheduledTimer(withTimeInterval: step, repeats: true) { [weak self] _ in
            guard let self = self, !self.bgFrames.isEmpty else { return }
            self.bgFrameIndex = (self.bgFrameIndex + 1) % self.bgFrames.count
            self.setNeedsDisplay()
        }
    }

    func stopBackground() {
        bgTimer?.invalidate()
        bgTimer = nil
    }

    override func didMoveToWindow() {
        super.didMoveToWindow()
        if window == nil {
            stopBackground()
        } else {
            startBgTimerIfNeeded()
        }
    }

    deinit {
        bgTimer?.invalidate()
    }

    // MARK: - 帧解码（主线程调用，解码在后台，只保留最新一帧）

    func submitFrame(_ data: Data) {
        if decoding {
            pendingData = data
            return
        }
        decoding = true
        decode(data)
    }

    private func decode(_ data: Data) {
        let g = frameGen
        decodeQueue.async { [weak self] in
            let img = UIImage(data: data)
            DispatchQueue.main.async {
                guard let self = self else { return }
                if g == self.frameGen, let img = img {
                    self.image = img
                    self.setNeedsDisplay()
                }
                if let next = self.pendingData {
                    self.pendingData = nil
                    self.decode(next)
                } else {
                    self.decoding = false
                }
            }
        }
    }

    // MARK: - 绘制

    override func draw(_ rect: CGRect) {
        guard let ctx = UIGraphicsGetCurrentContext() else { return }

        // 背景层：cover 居中裁剪铺满整屏
        if !bgFrames.isEmpty {
            let b = bgFrames[min(bgFrameIndex, bgFrames.count - 1)]
            if b.size.width > 0, b.size.height > 0 {
                let scale = max(bounds.width / b.size.width, bounds.height / b.size.height)
                let w = b.size.width * scale
                let h = b.size.height * scale
                let r = CGRect(x: (bounds.width - w) / 2, y: (bounds.height - h) / 2, width: w, height: h)
                b.draw(in: r)
            }
        } else {
            ctx.setFillColor(UIColor.black.cgColor)
            ctx.fill(bounds)
        }

        if let img = image, img.size.width > 0, img.size.height > 0 {
            let scale = min(bounds.width / img.size.width, bounds.height / img.size.height)
            let w = img.size.width * scale
            let h = img.size.height * scale
            displayRect = CGRect(x: (bounds.width - w) / 2, y: (bounds.height - h) / 2, width: w, height: h)
            img.draw(in: displayRect)
        } else {
            displayRect = .zero
            if !statusText.isEmpty {
                let para = NSMutableParagraphStyle()
                para.alignment = .center
                let attrs: [NSAttributedString.Key: Any] = [
                    .font: UIFont.systemFont(ofSize: 15),
                    .foregroundColor: UIColor(white: 0.62, alpha: 1),
                    .paragraphStyle: para,
                ]
                let ns = statusText as NSString
                let bound = ns.boundingRect(
                    with: CGSize(width: bounds.width - 40, height: .greatestFiniteMagnitude),
                    options: [.usesLineFragmentOrigin], attributes: attrs, context: nil)
                ns.draw(in: CGRect(x: 20, y: (bounds.height - bound.height) / 2,
                                   width: bounds.width - 40, height: bound.height),
                        withAttributes: attrs)
            }
        }
    }

    // MARK: - 触控

    private func norm(_ p: CGPoint) -> (Float, Float) {
        guard displayRect.width > 0, displayRect.height > 0 else { return (0.5, 0.5) }
        let x = min(max((p.x - displayRect.minX) / displayRect.width, 0), 1)
        let y = min(max((p.y - displayRect.minY) / displayRect.height, 0), 1)
        return (Float(x), Float(y))
    }

    private func centroidY(_ touches: [UITouch]) -> CGFloat {
        var sum: CGFloat = 0
        let n = min(touches.count, 2)
        for i in 0..<n { sum += touches[i].location(in: self).y }
        return sum / CGFloat(n)
    }

    override func touchesBegan(_ touches: Set<UITouch>, with event: UIEvent?) {
        guard let c = client, inputEnabled, c.connected else { return }
        guard touches.count == 1, let t = touches.first else { return }
        let p = t.location(in: self)
        (lastX, lastY) = norm(p)
        downPoint = p
        moved = false
        longFired = false
        scrolling = false
        leftDown = true
        c.mouse("down", x: lastX, y: lastY, button: "left")

        longTimer?.invalidate()
        longTimer = Timer.scheduledTimer(withTimeInterval: 0.52, repeats: false) { [weak self] _ in
            guard let self = self, self.leftDown, !self.moved else { return }
            self.leftDown = false
            self.longFired = true
            c.mouse("up", x: self.lastX, y: self.lastY, button: "left")
            c.mouse("click", x: self.lastX, y: self.lastY, button: "right")
            UIImpactFeedbackGenerator(style: .medium).impactOccurred()
        }
    }

    override func touchesMoved(_ touches: Set<UITouch>, with event: UIEvent?) {
        guard let c = client, inputEnabled, c.connected else { return }
        let all = Array((event?.allTouches ?? touches)).filter { $0.phase == .moved || $0.phase == .stationary }

        if all.count >= 2 {
            longTimer?.invalidate()
            if leftDown {
                leftDown = false
                c.mouse("up", x: lastX, y: lastY, button: "left")
            }
            longFired = true
            if !scrolling {
                scrolling = true
                scrollLastY = centroidY(all)
                scrollAcc = 0
            }
            let cy = centroidY(all)
            let dy = scrollLastY - cy           // 手指上滑 => 滚轮正值
            scrollLastY = cy
            scrollAcc += dy
            let step: CGFloat = 26
            let n = Int(scrollAcc / step)
            if n != 0 {
                scrollAcc -= CGFloat(n) * step
                c.mouse("wheel", x: lastX, y: lastY, button: "left", delta: Float(max(-6, min(6, n))))
            }
            return
        }

        if let t = touches.first, leftDown, !longFired {
            let p = t.location(in: self)
            if !moved && hypot(p.x - downPoint.x, p.y - downPoint.y) > 8 {
                moved = true
                longTimer?.invalidate()
            }
            if moved {
                let now = CACurrentMediaTime()
                (lastX, lastY) = norm(p)
                if now - lastMoveAt >= 0.012 {
                    lastMoveAt = now
                    c.mouse("move", x: lastX, y: lastY, button: "left")
                }
            }
        }
    }

    override func touchesEnded(_ touches: Set<UITouch>, with event: UIEvent?) {
        finishTouches()
    }

    override func touchesCancelled(_ touches: Set<UITouch>, with event: UIEvent?) {
        finishTouches()
    }

    private func finishTouches() {
        longTimer?.invalidate()
        if leftDown {
            leftDown = false
            client?.mouse("up", x: lastX, y: lastY, button: "left")
        }
        scrolling = false
        longFired = false
    }

    func rightClickAtLast() {
        client?.mouse("click", x: lastX, y: lastY, button: "right")
    }

    func resetInput() {
        longTimer?.invalidate()
        leftDown = false
        scrolling = false
        longFired = false
    }

    /// 断开/失败时清掉最后一帧远程桌面，露出背景与状态提示（返回连接界面）。
    func clearFrame() {
        frameGen += 1
        pendingData = nil
        image = nil
        displayRect = .zero
        setNeedsDisplay()
    }
}
