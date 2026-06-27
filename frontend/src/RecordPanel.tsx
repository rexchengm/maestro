import { Disc3, Square, Globe2 } from "lucide-react";

/** 录制工作台：示教录制为主角 —— 你去目标应用正常操作，后台在点击时自动抓关键步骤。
 * 与「截图台」(手动一步步截图建步骤) 的布局刻意不同。 */
export function RecordPanel({
  recording,
  onToggle,
  browserOn,
  browserBusy,
  onToggleBrowser,
  autoAppSwitch,
  onToggleAuto,
  stepCount,
  frontApp
}: {
  recording: boolean;
  onToggle: () => void;
  browserOn: boolean;
  browserBusy: boolean;
  onToggleBrowser: () => void;
  autoAppSwitch: boolean;
  onToggleAuto: (v: boolean) => void;
  stepCount: number;
  frontApp?: string | null;
}) {
  return (
    <div className="record-panel">
      <div className="rp-card">
        <div className={recording ? "rp-disc on" : "rp-disc"}>
          <Disc3 size={40} className={recording ? "spin" : undefined} />
        </div>
        <h2>{recording ? "录制中…" : "示教录制"}</h2>
        <p>
          按开始 → 切到目标应用<b>正常操作一遍</b> → 每次点击在后台自动存为带
          「文字锚点 + 图像模板 + 坐标」三重定位的步骤（中文输入自动还原成汉字、切应用自动补步骤）→ 停止。
          <br />
          <span className="rp-dim">录制期间屏幕归你，正常用就行；录的是你操作的「效果」。</span>
        </p>
        <button className={recording ? "btn danger lg" : "btn primary lg"} onClick={onToggle}>
          {recording ? (
            <>
              <Square size={16} /> 停止录制
            </>
          ) : (
            <>
              <Disc3 size={16} /> 开始示教录制
            </>
          )}
        </button>
        <div className="rp-meta">
          已录 <b>{stepCount}</b> 步{frontApp ? <> · 前台 <b>{frontApp}</b></> : null}
        </div>
      </div>

      <div className="rp-opts">
        <label className="switch-line">
          <input type="checkbox" checked={autoAppSwitch} onChange={(e) => onToggleAuto(e.target.checked)} />
          切换应用时自动补「切换应用」步骤
        </label>
        <button className={browserOn ? "chip on" : "chip"} onClick={onToggleBrowser} disabled={browserBusy}>
          <Globe2 size={13} /> {browserBusy ? "处理中…" : browserOn ? "网页录制浏览器已开" : "开网页录制浏览器（录网页流程）"}
        </button>
      </div>
      <div className="rp-tip">
        录网页流程先开「网页录制浏览器」：用独立 Chromium（独立登录态、不动你日常 Chrome），点击记成 CSS 选择器 + 视觉兜底，并自动抓页面接口请求。
        <br />要手动一步步截图建步骤？去左侧「截图」台。
      </div>
    </div>
  );
}
