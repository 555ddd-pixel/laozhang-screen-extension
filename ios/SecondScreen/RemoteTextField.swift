import UIKit

/// 隐藏输入框：只把输入法「已上屏」的文字和退格交给电脑
final class RemoteTextField: UITextField {

    var onBackspace: (() -> Void)?

    override func deleteBackward() {
        if markedTextRange == nil && (text ?? "").isEmpty {
            onBackspace?()
            return
        }
        super.deleteBackward()
    }

    override func canPerformAction(_ action: Selector, withSender sender: Any?) -> Bool {
        false
    }
}
