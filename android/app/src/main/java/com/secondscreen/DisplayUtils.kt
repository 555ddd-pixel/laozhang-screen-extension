package com.secondscreen

import android.app.Activity
import android.os.Build
import kotlin.math.roundToInt

/** 屏幕刷新率相关：取设备上限并尽量把窗口切到最高刷新率（如 120Hz 平板）。 */
object DisplayUtils {

    @Suppress("DEPRECATION")
    private fun currentDisplay(activity: Activity) =
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) activity.display
        else activity.windowManager.defaultDisplay

    /** 设备可达到的最高刷新率（Hz），用于 hello 上报给电脑端做自动帧率上限。 */
    fun maxRefreshRate(activity: Activity): Int {
        return try {
            val modes = currentDisplay(activity)?.supportedModes
            val hz = modes?.maxOfOrNull { it.refreshRate } ?: 60f
            hz.roundToInt().coerceIn(30, 240)
        } catch (_: Throwable) {
            60
        }
    }

    /** 将窗口切到最高刷新率对应的显示模式（系统不允许时静默失败）。 */
    fun applyMaxRefreshRate(activity: Activity) {
        try {
            val display = currentDisplay(activity) ?: return
            val modes = display.supportedModes ?: return
            if (modes.isEmpty()) return
            val best = modes.maxByOrNull { it.refreshRate } ?: return
            val lp = activity.window.attributes
            if (lp.preferredDisplayModeId != best.modeId) {
                lp.preferredDisplayModeId = best.modeId
                activity.window.attributes = lp
            }
        } catch (_: Throwable) {
        }
    }
}
