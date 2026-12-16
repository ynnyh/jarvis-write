// 看板可视化单测:钉住状态时间线的贪心车道排布(重叠事实分行不遮挡) +
// 点击事实条展示详情并可跳章;关系图谱点击节点高亮子图并在详情面板展示关系与出场章节。
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, cleanup } from "@testing-library/react";
import type { FactSpan } from "../api";

const mocks = vi.hoisted(() => ({
  factsTimeline: vi.fn(),
  characters: vi.fn(),
}));
vi.mock("../api", () => ({ api: mocks }));

import TimelineBoard, { packFactLanes } from "../panels/board/TimelineBoard";
import GraphBoard from "../panels/board/GraphBoard";

describe("TimelineBoard 车道排布与详情交互", () => {
  beforeEach(() => vi.clearAllMocks());
  afterEach(() => cleanup());

  it("packFactLanes:重叠事实分入不同车道,首尾不重叠复用同一车道", () => {
    const facts: FactSpan[] = [
      { content: "断臂", fact_type: "state", importance: "critical", valid_from: 1, valid_until: 5 },
      { content: "持玉佩", fact_type: "possession", importance: "major", valid_from: 2, valid_until: 8 },
      { content: "入京", fact_type: "location", importance: "minor", valid_from: 6, valid_until: 10 },
    ];
    const lanes = packFactLanes(facts, 10);
    // 1-5 与 6-10 同在泳道 0, 2-8 因与 1-5 重叠落到泳道 1
    expect(lanes.length).toBe(2);
    expect(lanes[0].map((f) => f.content)).toEqual(["断臂", "入京"]);
    expect(lanes[1].map((f) => f.content)).toEqual(["持玉佩"]);
  });

  it("点击事实条弹出详情卡并支持跳章", async () => {
    mocks.factsTimeline.mockResolvedValue({
      max_chapter: 10,
      other_entities_count: 0,
      tracks: [{
        entity_id: 1, name: "林青", retired: false,
        facts: [
          { content: "身中寒毒", fact_type: "state", importance: "critical", valid_from: 3, valid_until: 7 },
        ],
      }],
    });
    const onGoto = vi.fn();
    render(<TimelineBoard pid={1} onGotoChapter={onGoto} />);

    const bar = await screen.findByRole("button", { name: "身中寒毒" });
    fireEvent.click(bar);
    expect(screen.getByTestId("timeline-detail")).toHaveTextContent("身中寒毒");
    fireEvent.click(screen.getByRole("button", { name: /去第 3 章/ }));
    expect(onGoto).toHaveBeenCalledWith(3);
  });
});

describe("GraphBoard 节点选中与详情卡", () => {
  beforeEach(() => vi.clearAllMocks());
  afterEach(() => cleanup());

  it("点击节点高亮并在右侧展示关系与出场章节,支持跳章", async () => {
    mocks.characters.mockResolvedValue({
      characters: [
        {
          id: 10, name: "沈砚", entity_type: "character", profile: "账房先生",
          retired: false, appearance_chapters: [1, 4],
          relations: [{ other_name: "顾明", description: "暗中合作", valid_from: 1, valid_until: null, status: "confirmed" }],
        },
        {
          id: 11, name: "顾明", entity_type: "faction", profile: "商帮首领",
          retired: false, appearance_chapters: [2],
          relations: [],
        },
      ],
    });
    const onGoto = vi.fn();
    render(<GraphBoard pid={1} onGotoChapter={onGoto} />);

    const node = await screen.findByRole("button", { name: "沈砚" });
    fireEvent.click(node);
    const detail = screen.getByTestId("graph-detail");
    expect(detail).toHaveTextContent("账房先生");
    expect(detail).toHaveTextContent("暗中合作");

    fireEvent.click(screen.getByRole("button", { name: "第4章" }));
    expect(onGoto).toHaveBeenCalledWith(4);
  });
});
