package com.secondscreen

import android.content.Context
import android.util.AttributeSet
import android.view.KeyEvent
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.InputConnection
import android.view.inputmethod.InputConnectionWrapper
import androidx.appcompat.widget.AppCompatEditText

/**
 * 隐藏输入框：只把「已上屏」的文字/退格交给远端。
 * 拼音等输入法的组合中内容（setComposingText）不发送、不回显，避免把拼音字母打进电脑。
 */
class RemoteEditText @JvmOverloads constructor(
    context: Context, attrs: AttributeSet? = null, defStyleAttr: Int = androidx.appcompat.R.attr.editTextStyle
) : AppCompatEditText(context, attrs, defStyleAttr) {

    var onCommit: ((String) -> Unit)? = null
    var onBackspace: ((Int) -> Unit)? = null
    var onEditorKey: ((Int) -> Unit)? = null

    override fun onCreateInputConnection(outAttrs: EditorInfo): InputConnection? {
        val base = super.onCreateInputConnection(outAttrs) ?: return null
        outAttrs.imeOptions = outAttrs.imeOptions or
                EditorInfo.IME_FLAG_NO_EXTRACT_UI or EditorInfo.IME_FLAG_NO_FULLSCREEN

        return object : InputConnectionWrapper(base, true) {

            override fun commitText(text: CharSequence?, newCursorPosition: Int): Boolean {
                if (!text.isNullOrEmpty()) onCommit?.invoke(text.toString())
                // 消费掉，不让文字留在本输入框里
                return true
            }

            override fun setComposingText(text: CharSequence?, newCursorPosition: Int): Boolean {
                // 输入法组合中（拼音/候选）忽略，只等 commitText
                return true
            }

            override fun finishComposingText(): Boolean = true

            override fun setComposingRegion(start: Int, end: Int): Boolean = true

            override fun deleteSurroundingText(beforeLength: Int, afterLength: Int): Boolean {
                if (beforeLength > 0) onBackspace?.invoke(beforeLength)
                return true
            }

            override fun deleteSurroundingTextInCodePoints(beforeLength: Int, afterLength: Int): Boolean {
                if (beforeLength > 0) onBackspace?.invoke(beforeLength)
                return true
            }

            override fun sendKeyEvent(event: KeyEvent?): Boolean {
                if (event == null) return true
                if (event.action == KeyEvent.ACTION_DOWN) {
                    when (event.keyCode) {
                        KeyEvent.KEYCODE_DEL -> onBackspace?.invoke(1)
                        KeyEvent.KEYCODE_FORWARD_DEL -> onEditorKey?.invoke(KeyEvent.KEYCODE_FORWARD_DEL)
                        KeyEvent.KEYCODE_ENTER, KeyEvent.KEYCODE_NUMPAD_ENTER ->
                            onEditorKey?.invoke(KeyEvent.KEYCODE_ENTER)
                        KeyEvent.KEYCODE_TAB -> onEditorKey?.invoke(KeyEvent.KEYCODE_TAB)
                        KeyEvent.KEYCODE_ESCAPE -> onEditorKey?.invoke(KeyEvent.KEYCODE_ESCAPE)
                        KeyEvent.KEYCODE_DPAD_UP -> onEditorKey?.invoke(KeyEvent.KEYCODE_DPAD_UP)
                        KeyEvent.KEYCODE_DPAD_DOWN -> onEditorKey?.invoke(KeyEvent.KEYCODE_DPAD_DOWN)
                        KeyEvent.KEYCODE_DPAD_LEFT -> onEditorKey?.invoke(KeyEvent.KEYCODE_DPAD_LEFT)
                        KeyEvent.KEYCODE_DPAD_RIGHT -> onEditorKey?.invoke(KeyEvent.KEYCODE_DPAD_RIGHT)
                        else -> { /* 字符键由输入法走 commitText */ }
                    }
                }
                return true
            }

            override fun performEditorAction(actionCode: Int): Boolean {
                onEditorKey?.invoke(KeyEvent.KEYCODE_ENTER)
                return true
            }
        }
    }
}
