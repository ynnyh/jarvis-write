// 全站 <textarea> 自动增高引擎:
// 1) 与 CSS `field-sizing: content` 互补——兼容所有 Chromium / WebView2 / Safari / Firefox，
//    同时在 React 受控赋值(如「随机灵感」「打开已有架构/大纲编辑」)后也能立即展开，不截断内容。
// 2) 自动在 computed minHeight 与 maxHeight(默认 60vh) 之间平滑伸缩，超出上限再出纵向滚动条。
// 3) 支持单个文本框加 `data-no-autogrow` 退出自动增高，也尊重用户手动拖大的高度。

const DEFAULT_MIN_H = 84;
const DEFAULT_MAX_RATIO = 0.6;
const DEFAULT_MAX_FLOOR = 240;

function parsePx(value: string | null | undefined): number | null {
  if (!value || value === "none" || value === "auto" || value === "normal") return null;
  const n = Number.parseFloat(value);
  return Number.isFinite(n) && n > 0 ? n : null;
}

/** 按当前文本内容重算单个 textarea 的高度 */
export function resizeTextarea(el: HTMLTextAreaElement): void {
  if (!el || el.hasAttribute("data-no-autogrow")) return;
  if (el.offsetParent === null && typeof window !== "undefined") {
    // 不可见元素(display:none / 未挂载)scrollHeight 常为 0，等可见时再算；
    // 但 jsdom 测试环境 offsetParent 恒为 null，故仅在真实有布局的浏览器里跳过 hidden
    const cs = window.getComputedStyle(el);
    if (cs.display === "none" || cs.visibility === "hidden") return;
  }

  const cs = typeof window !== "undefined" ? window.getComputedStyle(el) : null;
  const minH = parsePx(cs?.minHeight) ?? DEFAULT_MIN_H;
  const fallbackMax = Math.max(
    DEFAULT_MAX_FLOOR,
    Math.round(((typeof window !== "undefined" && window.innerHeight) || 800) * DEFAULT_MAX_RATIO),
  );
  const maxH = Math.max(minH, parsePx(cs?.maxHeight) ?? fallbackMax);

  // border-box 下 height 包含上下边框，把边框厚度补上避免出现多余 2px 滚动条
  const borderBox = !cs || cs.boxSizing === "border-box";
  const borderY = borderBox
    ? (parsePx(cs?.borderTopWidth) ?? 0) + (parsePx(cs?.borderBottomWidth) ?? 0)
    : 0;

  // 若用户手动把文本框拖得比上次自动算出的高度更高，保留用户拖出的高度作下限
  const prevAuto = Number.parseFloat(el.dataset.autogrowH || "");
  const curInline = parsePx(el.style.height);
  const userFloor =
    Number.isFinite(prevAuto) && curInline !== null && curInline > prevAuto + 4
      ? Math.min(curInline, maxH)
      : minH;

  el.style.height = "auto";
  const contentH = Math.ceil(el.scrollHeight + borderY);
  const next = Math.max(userFloor, Math.min(contentH, maxH));

  el.style.height = `${next}px`;
  el.style.overflowY = contentH > maxH ? "auto" : "hidden";
  el.dataset.autogrowH = String(next);
}

/** 扫描容器内全部参与自动增高的 textarea 并重算高度 */
export function resizeAllTextareas(root: ParentNode = document): void {
  const list = root.querySelectorAll<HTMLTextAreaElement>("textarea:not([data-no-autogrow])");
  list.forEach((ta) => resizeTextarea(ta));
}

let installedCleanup: (() => void) | null = null;

/** 在应用启动时注册一次全局监听，全站 40+ 处 textarea 零入侵即刻获得自动增高 */
export function installGlobalAutoGrowTextarea(): () => void {
  if (installedCleanup) return installedCleanup;
  if (typeof document === "undefined" || typeof window === "undefined") {
    return () => {};
  }

  let rafId = 0;
  const scheduleScan = () => {
    if (rafId) return;
    rafId = window.requestAnimationFrame(() => {
      rafId = 0;
      resizeAllTextareas(document);
    });
  };

  const onTarget = (e: Event) => {
    const t = e.target;
    if (t instanceof HTMLTextAreaElement) {
      resizeTextarea(t);
    }
  };

  const onClick = () => {
    // 按钮触发 React 受控赋值(例如「随机灵感」「加载模板」「展开编辑」)后下一帧同步高度
    scheduleScan();
  };

  document.addEventListener("input", onTarget, true);
  document.addEventListener("change", onTarget, true);
  document.addEventListener("focusin", onTarget, true);
  document.addEventListener("click", onClick, true);
  document.addEventListener("toggle", scheduleScan, true);
  window.addEventListener("resize", scheduleScan);

  let observer: MutationObserver | null = null;
  const target = document.body || document.documentElement;
  if (typeof MutationObserver !== "undefined" && target) {
    observer = new MutationObserver((mutations) => {
      for (const m of mutations) {
        if (m.addedNodes.length > 0) {
          scheduleScan();
          break;
        }
      }
    });
    observer.observe(target, { childList: true, subtree: true });
  }

  scheduleScan();

  const cleanup = () => {
    if (rafId) window.cancelAnimationFrame(rafId);
    document.removeEventListener("input", onTarget, true);
    document.removeEventListener("change", onTarget, true);
    document.removeEventListener("focusin", onTarget, true);
    document.removeEventListener("click", onClick, true);
    document.removeEventListener("toggle", scheduleScan, true);
    window.removeEventListener("resize", scheduleScan);
    observer?.disconnect();
    installedCleanup = null;
  };
  installedCleanup = cleanup;
  return cleanup;
}
