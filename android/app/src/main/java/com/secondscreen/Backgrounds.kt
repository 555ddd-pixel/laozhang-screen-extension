package com.secondscreen

import android.annotation.TargetApi
import android.content.Context
import android.graphics.BitmapFactory
import android.graphics.ImageDecoder
import android.graphics.drawable.BitmapDrawable
import android.graphics.drawable.Drawable
import android.net.Uri
import android.os.Build
import androidx.core.content.ContextCompat
import java.io.File

/**
 * 背景图管理：
 * - 默认：随包自带的 bg_default（preview 背景图）
 * - 自定义：从相册 / 文件选择图片或动图（gif / webp），复制到 App 私有目录后生效
 * - API 28+ 用 ImageDecoder 解码，GIF / 动态 WebP 返回 AnimatedImageDrawable 自动播放
 */
object Backgrounds {
    private const val FILE_NAME = "custom_bg"
    const val MAX_BYTES = 64L * 1024 * 1024

    private fun customFile(ctx: Context): File = File(ctx.filesDir, FILE_NAME)

    fun hasCustom(ctx: Context): Boolean {
        val f = customFile(ctx)
        return f.isFile && f.length() > 0L
    }

    fun reset(ctx: Context) {
        try {
            val f = customFile(ctx)
            if (f.exists()) f.delete()
        } catch (_: Throwable) {
        }
    }

    /** 把选中的图片 / 动图复制进私有目录（≤64MB）；成功返回 true。 */
    fun saveFromUri(ctx: Context, uri: Uri): Boolean {
        return try {
            val tmp = File(ctx.filesDir, "$FILE_NAME.tmp")
            if (tmp.exists()) tmp.delete()
            val input = ctx.contentResolver.openInputStream(uri) ?: return false
            var total = 0L
            input.use { ins ->
                tmp.outputStream().use { out ->
                    val buf = ByteArray(64 * 1024)
                    while (true) {
                        val n = ins.read(buf)
                        if (n <= 0) break
                        total += n
                        if (total > MAX_BYTES) {
                            out.close()
                            tmp.delete()
                            return false
                        }
                        out.write(buf, 0, n)
                    }
                }
            }
            if (tmp.length() <= 0L) {
                tmp.delete()
                return false
            }
            val dst = customFile(ctx)
            if (dst.exists()) dst.delete()
            val ok = tmp.renameTo(dst)
            if (!ok) {
                tmp.delete()
            }
            ok
        } catch (_: Throwable) {
            false
        }
    }

    /** 判断当前自定义背景是否为动图（gif / webp）且系统支持动画播放。 */
    fun isAnimated(ctx: Context): Boolean {
        return try {
            val f = customFile(ctx)
            if (!f.isFile) return false
            val head = ByteArray(12)
            f.inputStream().use { if (it.read(head) < 12) return false }
            val gif = head[0] == 'G'.code.toByte() && head[1] == 'I'.code.toByte() && head[2] == 'F'.code.toByte()
            val webp = String(head, 0, 4, Charsets.ISO_8859_1) == "RIFF" &&
                String(head, 8, 4, Charsets.ISO_8859_1) == "WEBP"
            (gif || webp) && Build.VERSION.SDK_INT >= 28
        } catch (_: Throwable) {
            false
        }
    }

    /** 载入当前背景：自定义优先，失败或未设置则回退内置默认图。 */
    fun load(ctx: Context): Drawable? {
        val custom = customFile(ctx)
        if (custom.isFile && custom.length() > 0L) {
            try {
                if (Build.VERSION.SDK_INT >= 28) {
                    return decodeApi28(custom)
                }
                staticDrawable(ctx, custom)?.let { return it }
            } catch (_: Throwable) {
                // 损坏 / 不支持的文件：回退默认背景
            }
        }
        return defaultDrawable(ctx)
    }

    @TargetApi(28)
    private fun decodeApi28(f: File): Drawable {
        val src = ImageDecoder.createSource(f)
        return ImageDecoder.decodeDrawable(src)
    }

    private fun staticDrawable(ctx: Context, f: File): Drawable? {
        val bmp = try {
            BitmapFactory.decodeFile(f.absolutePath)
        } catch (_: Throwable) {
            null
        } ?: return null
        return BitmapDrawable(ctx.resources, bmp)
    }

    private fun defaultDrawable(ctx: Context): Drawable? = try {
        ContextCompat.getDrawable(ctx, R.drawable.bg_default)
    } catch (_: Throwable) {
        null
    }
}
