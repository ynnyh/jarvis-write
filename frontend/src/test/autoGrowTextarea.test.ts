import { afterEach, describe, expect, it } from "vitest";
import {
  installGlobalAutoGrowTextarea,
  resizeAllTextareas,
  resizeTextarea,
} from "../utils/autoGrowTextarea";

describe("autoGrowTextarea", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("随内容自动增高并在未超上限时隐藏滚动条", () => {
    const ta = document.createElement("textarea");
    ta.style.minHeight = "84px";
    ta.style.maxHeight = "320px";
    document.body.appendChild(ta);

    Object.defineProperty(ta, "scrollHeight", { configurable: true, value: 180 });
    resizeTextarea(ta);

    expect(ta.style.height).toBe("180px");
    expect(ta.style.overflowY).toBe("hidden");
  });

  it("内容超过 maxHeight 时封顶并开启纵向滚动", () => {
    const ta = document.createElement("textarea");
    ta.style.minHeight = "84px";
    ta.style.maxHeight = "260px";
    document.body.appendChild(ta);

    Object.defineProperty(ta, "scrollHeight", { configurable: true, value: 620 });
    resizeTextarea(ta);

    expect(ta.style.height).toBe("260px");
    expect(ta.style.overflowY).toBe("auto");
  });

  it("内容很少时不低于 minHeight", () => {
    const ta = document.createElement("textarea");
    ta.style.minHeight = "90px";
    document.body.appendChild(ta);

    Object.defineProperty(ta, "scrollHeight", { configurable: true, value: 36 });
    resizeTextarea(ta);

    expect(ta.style.height).toBe("90px");
    expect(ta.style.overflowY).toBe("hidden");
  });

  it("带 data-no-autogrow 的文本框不受影响", () => {
    const ta = document.createElement("textarea");
    ta.setAttribute("data-no-autogrow", "1");
    ta.style.height = "60px";
    document.body.appendChild(ta);

    Object.defineProperty(ta, "scrollHeight", { configurable: true, value: 220 });
    resizeAllTextareas(document);

    expect(ta.style.height).toBe("60px");
  });

  it("全局安装后响应 input 事件自动撑高", () => {
    const cleanup = installGlobalAutoGrowTextarea();
    try {
      const ta = document.createElement("textarea");
      ta.style.minHeight = "84px";
      ta.style.maxHeight = "400px";
      document.body.appendChild(ta);

      Object.defineProperty(ta, "scrollHeight", { configurable: true, value: 210 });
      ta.dispatchEvent(new Event("input", { bubbles: true }));

      expect(ta.style.height).toBe("210px");
      expect(ta.style.overflowY).toBe("hidden");
    } finally {
      cleanup();
    }
  });
});
