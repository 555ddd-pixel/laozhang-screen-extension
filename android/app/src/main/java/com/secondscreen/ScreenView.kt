package com.secondscreen

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.RectF
import android.graphics.drawable.Animatable
import android.graphics.drawable.Drawable
import android.os.Handler
import android.os.Looper
import android.util.AttributeSet
import android.view.HapticFeedbackConstants
import android.view.MotionEvent
import android.view.View
import android.view.ViewConfiguration
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min

/**
 * 画面渲染 + 触控采集。
 * - 解码在独立线程，主线程只负责 drawBitmap；解码期间只保留最新一帧（自动丢旧帧降延迟）
 * - 单指：按下=左键按下，移动=拖动，抬起=松开；长按 520ms = 右键单击
 * - 双指：滚轮滚动
 */
class ScreenView @JvmOverloads constructor(
    context: Context, attrs: AttributeSet? = null, defStyleAttr: Int = 0
) : View(context, attrs, defStyleAttr) {

    var client: RemoteClient? = null
    var inputEnabled: Boolean = true

    var statusText: String = ""
        set(value) {
            field = value
            invalidate()
        }

    private val main = Handler(Looper.getMainLooper())
    private val decoder = Executors.newSingleThreadExecutor { r ->
        Thread(r, "jpeg-decode").apply { isDaemon = true }
    }
    private val latestFrame = AtomicReference<ByteArray?>(null)
    private val decoding = AtomicBoolean(false)

    @Volatile
    private var bitmap: Bitmap? = null

    private val bmpPaint = Paint(Paint.FILTER_BITMAP_FLAG or Paint.ANTI_ALIAS_FLAG)
    private val bgPaint = Paint().apply { color = Color.BLACK }
    private val statusPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#E5E7EB")
        textAlign = Paint.Align.CENTER
        setShadowLayer(6f, 0f, 1f, Color.parseColor("#CC000000"))
    }

    // ---- 背景图（默认内置图 / 自定义图片或 GIF·WebP 动图）----
    @Volatile
    private var bgDrawable: Drawable? = null
    private var bgLoading = false
    private var bgPending = false
    @Volatile
    private var destroyed = false
    private val bgLoader = Executors.newSingleThreadExecutor { r ->
        Thread(r, "bg-load").apply { isDaemon = true }
    }

    /** 画面在 View 中的实际显示矩形（含黑边） */
    private val dst = RectF()

    private val touchSlop = ViewConfiguration.get(context).scaledTouchSlop
    private val density = resources.displayMetrics.density

    // 触控状态
    private var leftDown = false
    private var scrolling = false
    private var lastX = 0.5f
    private var lastY = 0.5f
    private var downX = 0f
    private var downY = 0f
    private var moved = false
    private var longFired = false
    private var scrollLastY = 0f
    private var scrollAcc = 0f
    private var lastMoveSentAt = 0L

    private val longPressRunnable = Runnable {
        if (leftDown && !moved) {
            val c = client
            leftDown = false
            longFired = true
            c?.mouse("up", lastX, lastY, "left")
            c?.mouse("click", lastX, lastY, "right")
            performHapticFeedback(HapticFeedbackConstants.LONG_PRESS)
        }
    }

    // ------------------------------------------------------------ 帧处理
    /** 断线后是否继续展示远程画面（clearFrame 后丢弃在途帧） */
    @Volatile
    private var showFrames = true

    /** 任意线程可调用 */
    fun submitFrame(data: ByteArray) {
        showFrames = true
        latestFrame.set(data)
        if (decoding.compareAndSet(false, true)) {
            decoder.execute { drainFrames() }
        }
    }

    private fun drainFrames() {
        try {
            while (true) {
                val data = latestFrame.getAndSet(null) ?: break
                val bmp = try {
                    BitmapFactory.decodeByteArray(data, 0, data.size)
                } catch (_: Throwable) {
                    null
                }
                if (bmp != null) {
                    main.post { applyBitmap(bmp) }
                }
            }
        } finally {
            decoding.set(false)
            if (latestFrame.get() != null && decoding.compareAndSet(false, true)) {
                decoder.execute { drainFrames() }
            }
        }
    }

    private fun applyBitmap(bmp: Bitmap) {
        if (!showFrames) {
            if (!bmp.isRecycled) bmp.recycle()
            return
        }
        val old = bitmap
        bitmap = bmp
        if (old != null && old !== bmp && !old.isRecycled) {
            old.recycle()
        }
        invalidate()
    }

    /** 断开/失败时清掉最后一帧远程桌面，露出背景与状态提示（返回连接界面）。 */
    fun clearFrame() {
        showFrames = false
        latestFrame.set(null)
        val old = bitmap
        bitmap = null
        if (old != null && !old.isRecycled) old.recycle()
        invalidate()
    }

    fun shutdown() {
        destroyed = true
        main.removeCallbacks(longPressRunnable)
        decoder.shutdownNow()
        bgLoader.shutdownNow()
        bgDrawable?.let { old ->
            stopBg(old)
            old.callback = null
        }
        bgDrawable = null
        bitmap?.let { if (!it.isRecycled) it.recycle() }
        bitmap = null
    }

    // ------------------------------------------------------------ 背景图
    /** 重新载入背景（自定义优先，回退默认）。decode 在后台线程，主线程只替换 drawable。 */
    fun reloadBackground() {
        if (destroyed) return
        if (bgLoading) {
            bgPending = true
            return
        }
        bgLoading = true
        bgLoader.execute {
            val d = try {
                Backgrounds.load(context)
            } catch (_: Throwable) {
                null
            }
            main.post {
                bgLoading = false
                if (destroyed) {
                    d?.let { stopBg(it) }
                    return@post
                }
                val old = bgDrawable
                bgDrawable = d
                if (old != null && old !== d) {
                    stopBg(old)
                    old.callback = null
                }
                if (d != null) {
                    d.callback = this@ScreenView
                    if (isAttachedToWindow) startBg(d)
                }
                invalidate()
                if (bgPending) {
                    bgPending = false
                    reloadBackground()
                }
            }
        }
    }

    private fun startBg(d: Drawable) {
        if (d is Animatable && !d.isRunning) {
            try {
                d.start()
            } catch (_: Throwable) {
            }
        }
    }

    private fun stopBg(d: Drawable) {
        if (d is Animatable && d.isRunning) {
            try {
                d.stop()
            } catch (_: Throwable) {
            }
        }
    }

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        bgDrawable?.let { startBg(it) }
    }

    override fun onDetachedFromWindow() {
        bgDrawable?.let { stopBg(it) }
        super.onDetachedFromWindow()
    }

    override fun invalidateDrawable(drawable: Drawable) {
        // 动图逐帧回调 -> 重绘
        if (drawable === bgDrawable) invalidate()
        else super.invalidateDrawable(drawable)
    }

    // ------------------------------------------------------------ 绘制
    override fun onDraw(canvas: Canvas) {
        val vw = width.toFloat()
        val vh = height.toFloat()
        val bg = bgDrawable
        if (bg != null) {
            val iw = bg.intrinsicWidth
            val ih = bg.intrinsicHeight
            if (iw > 0 && ih > 0) {
                // cover：等比缩放并居中裁剪，铺满整屏
                val scale = max(vw / iw, vh / ih)
                val w = iw * scale
                val h = ih * scale
                val l = ((vw - w) / 2f).toInt()
                val t = ((vh - h) / 2f).toInt()
                bg.setBounds(l, t, l + w.toInt(), t + h.toInt())
            } else {
                bg.setBounds(0, 0, width, height)
            }
            bg.draw(canvas)
        } else {
            canvas.drawRect(0f, 0f, vw, vh, bgPaint)
        }

        val bmp = bitmap
        if (bmp != null && !bmp.isRecycled && bmp.width > 0 && bmp.height > 0) {
            val scale = min(vw / bmp.width, vh / bmp.height)
            val w = bmp.width * scale
            val h = bmp.height * scale
            dst.set((vw - w) / 2f, (vh - h) / 2f, (vw + w) / 2f, (vh + h) / 2f)
            canvas.drawBitmap(bmp, null, dst, bmpPaint)
        } else {
            dst.setEmpty()
            if (statusText.isNotEmpty()) {
                statusPaint.textSize = 15f * density
                val lines = statusText.split("\n")
                val lh = statusPaint.textSize * 1.5f
                var y = vh / 2f - lh * (lines.size - 1) / 2f
                for (line in lines) {
                    canvas.drawText(line, vw / 2f, y, statusPaint)
                    y += lh
                }
            }
        }
    }

    override fun onSizeChanged(w: Int, h: Int, oldw: Int, oldh: Int) {
        super.onSizeChanged(w, h, oldw, oldh)
        invalidate()
    }

    // ------------------------------------------------------------ 触控
    fun rightClickAtLast() {
        client?.mouse("click", lastX, lastY, "right")
    }

    private fun normX(x: Float): Float {
        if (dst.width() <= 0f) return 0.5f
        return ((x - dst.left) / dst.width()).coerceIn(0f, 1f)
    }

    private fun normY(y: Float): Float {
        if (dst.height() <= 0f) return 0.5f
        return ((y - dst.top) / dst.height()).coerceIn(0f, 1f)
    }

    private fun centroidY(e: MotionEvent): Float {
        val n = min(e.pointerCount, 2)
        var s = 0f
        for (i in 0 until n) s += e.getY(i)
        return s / n
    }

    @SuppressLint("ClickableViewAccessibility")
    override fun onTouchEvent(event: MotionEvent): Boolean {
        val c = client ?: return true
        if (!inputEnabled || !c.connected) return true

        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                lastX = normX(event.x)
                lastY = normY(event.y)
                downX = event.x
                downY = event.y
                moved = false
                longFired = false
                scrolling = false
                leftDown = true
                c.mouse("down", lastX, lastY, "left")
                main.removeCallbacks(longPressRunnable)
                main.postDelayed(longPressRunnable, 520)
            }

            MotionEvent.ACTION_POINTER_DOWN -> {
                if (event.pointerCount >= 2) {
                    main.removeCallbacks(longPressRunnable)
                    if (leftDown) {
                        leftDown = false
                        c.mouse("up", lastX, lastY, "left")
                    }
                    scrolling = true
                    longFired = true
                    scrollLastY = centroidY(event)
                    scrollAcc = 0f
                }
            }

            MotionEvent.ACTION_MOVE -> {
                if (scrolling && event.pointerCount >= 2) {
                    val cy = centroidY(event)
                    val dy = scrollLastY - cy          // 手指上滑 => 滚轮向上（正值）
                    scrollLastY = cy
                    scrollAcc += dy
                    val step = 26f * density
                    val n = (scrollAcc / step).toInt()
                    if (n != 0) {
                        scrollAcc -= n * step
                        c.mouse("wheel", lastX, lastY, "left", n.coerceIn(-6, 6).toFloat())
                    }
                } else if (event.pointerCount == 1 && leftDown && !longFired) {
                    if (!moved && hypot(event.x - downX, event.y - downY) > touchSlop) {
                        moved = true
                        main.removeCallbacks(longPressRunnable)
                    }
                    if (moved) {
                        val now = System.nanoTime()
                        lastX = normX(event.x)
                        lastY = normY(event.y)
                        if (now - lastMoveSentAt >= 12_000_000L) {   // 约 80Hz 上限
                            lastMoveSentAt = now
                            c.mouse("move", lastX, lastY, "left")
                        }
                    }
                }
            }

            MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                main.removeCallbacks(longPressRunnable)
                if (leftDown) {
                    leftDown = false
                    c.mouse("up", lastX, lastY, "left")
                }
                scrolling = false
                longFired = false
            }
        }
        return true
    }

    override fun performClick(): Boolean {
        super.performClick()
        return true
    }
}
