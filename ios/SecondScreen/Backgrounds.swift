import UIKit

/// 背景图管理（与电脑端 / Android 端一致）：
/// - 默认：随包自带的 bg_default.jpg
/// - 自定义：从相册选择的图片 / GIF 动图，复制到 Documents/custom_bg 后生效
struct BgAsset {
    let frames: [UIImage]
    let duration: TimeInterval

    var isAnimated: Bool { frames.count > 1 }
}

enum Backgrounds {
    private static let fileName = "custom_bg"
    static let maxBytes = 64 * 1024 * 1024

    private static var customURL: URL {
        let dir = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
        return dir.appendingPathComponent(fileName)
    }

    static func hasCustom() -> Bool {
        let u = customURL
        guard FileManager.default.fileExists(atPath: u.path),
              let attrs = try? FileManager.default.attributesOfItem(atPath: u.path),
              let size = attrs[.size] as? NSNumber, size.intValue > 0 else { return false }
        return true
    }

    static func reset() {
        let u = customURL
        try? FileManager.default.removeItem(at: u)
    }

    /// 保存图片 / 动图原始数据（≤64MB）。成功返回 true。
    static func save(data: Data) -> Bool {
        guard !data.isEmpty, data.count <= maxBytes else { return false }
        // 头部校验：jpg / png / gif / webp / bmp
        guard sniffImage(data) != nil else { return false }
        do {
            let dst = customURL
            let dir = dst.deletingLastPathComponent()
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            try data.write(to: dst, options: .atomic)
            return true
        } catch {
            return false
        }
    }

    /// 仅支持 jpg / png / gif / webp / bmp
    private static func sniffImage(_ d: Data) -> String? {
        let b = [UInt8](d.prefix(12))
        guard b.count >= 4 else { return nil }
        if b[0] == 0xFF && b[1] == 0xD8 && b[2] == 0xFF { return "jpeg" }
        if b[0] == 0x89 && b[1] == 0x50 && b[2] == 0x4E && b[3] == 0x47 { return "png" }
        if b[0] == 0x47 && b[1] == 0x49 && b[2] == 0x46 && b[3] == 0x38 { return "gif" }
        if b.count >= 12 && b[0] == 0x52 && b[1] == 0x49 && b[2] == 0x46 && b[3] == 0x46
            && b[8] == 0x57 && b[9] == 0x45 && b[10] == 0x42 && b[11] == 0x50 { return "webp" }
        if b[0] == 0x42 && b[1] == 0x4D { return "bmp" }
        return nil
    }

    static func defaultImage() -> UIImage? {
        UIImage(named: "bg_default") ?? UIImage(data: defaultData() ?? Data())
    }

    private static func defaultData() -> Data? {
        guard let url = Bundle.main.url(forResource: "bg_default", withExtension: "jpg") else { return nil }
        return try? Data(contentsOf: url)
    }

    /// 载入当前背景：自定义优先，失败或未设置回退内置默认图。
    static func load() -> BgAsset? {
        if hasCustom(), let data = try? Data(contentsOf: customURL), let asset = decode(data) {
            return asset
        }
        guard let img = defaultImage() else { return nil }
        return BgAsset(frames: [img], duration: 0)
    }

    /// 解码图片数据；GIF 自动拆帧（按每帧 duration），静态图单帧。
    static func decode(_ data: Data) -> BgAsset? {
        guard let img = UIImage(data: data) else { return nil }
        if let frames = img.images, frames.count > 1 {
            // GIF 各帧时长：从 CGImageSource 读取；读不到时按 0.08s 均分
            let durs = gifFrameDurations(data)
            var total = durs.reduce(0, +)
            if total <= 0 || durs.count != frames.count {
                total = 0.08 * Double(frames.count)
            }
            return BgAsset(frames: frames, duration: total)
        }
        return BgAsset(frames: [img], duration: 0)
    }

    private static func gifFrameDurations(_ data: Data) -> [TimeInterval] {
        guard let src = CGImageSourceCreateWithData(data as CFData, nil) else { return [] }
        let n = CGImageSourceGetCount(src)
        var out: [TimeInterval] = []
        for i in 0..<n {
            var delay = 0.1
            if let props = CGImageSourceCopyPropertiesAtIndex(src, i, nil) as? [CFString: Any] {
                if let gif = props[kCGImagePropertyGIFDictionary] as? [CFString: Any] {
                    if let d = gif[kCGImagePropertyGIFUnclampedDelayTime] as? NSNumber, d.doubleValue > 0 {
                        delay = d.doubleValue
                    } else if let d = gif[kCGImagePropertyGIFDelayTime] as? NSNumber, d.doubleValue > 0 {
                        delay = d.doubleValue
                    }
                }
            }
            if delay < 0.02 { delay = 0.1 }
            out.append(delay)
        }
        return out
    }

    /// 从相册选中的 UIImage 转成可保存的数据（优先 PNG，压缩失败回退 JPEG）。
    static func encode(_ image: UIImage) -> Data? {
        if let png = image.pngData(), png.count <= maxBytes { return png }
        return image.jpegData(compressionQuality: 0.92)
    }
}
