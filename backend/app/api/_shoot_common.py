# app/api/_shoot_common.py
# -*- coding: utf-8 -*-
"""出片工作台公共逻辑(clips / birthday 共用):段单元归一化、参考图归属校验与 CRUD。

为什么放 api/ 而不是 engines/media/:
  这里直接操作 FastAPI UploadFile / HTTPException / Response、SQLAlchemy Session 和
  storage 磁盘路径,属于接口层公共工具(与 api/deps.py 同层),不引入任何引擎业务口径。
"""
from __future__ import annotations

from typing import Callable

from fastapi import HTTPException, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app import storage
from app.engines.media.text import clip


class ShootUpdateIn(BaseModel):
    """出片工作台整卡更新:前端按段归并好后整卡回传(段数 ≤ 个位数,整卡写一次更安全)。"""
    shoot: list[dict] = []


class RefLinkIn(BaseModel):
    """贴一张段参考图外链(生图站的图片地址,可能带时效签名)。"""
    url: str = ""
    note: str = ""


def shoot_unit_from_chunk(chunk: dict) -> dict:
    """从手卡的一个切段块派生「空段」出片单元:只带元信息,出片状态清零。"""
    return {
        "index": int(chunk.get("index", 0) or 0),
        "start_s": int(chunk.get("start_s", 0) or 0),
        "end_s": int(chunk.get("end_s", 0) or 0),
        "duration_s": int(chunk.get("duration_s", 0) or 0),
        "over_limit": bool(chunk.get("over_limit")),
        "subtitle": str(chunk.get("subtitle") or ""),
        "shot_seqs": list(chunk.get("shot_seqs") or []),
        "scenes": list(chunk.get("scenes") or []),
        "ref_images": [],
        "done": False,
        "result_link": "",
        "note": "",
    }


def find_shoot_unit(shoot: list | None, index: int) -> dict:
    """按段号找单元;找不到说明手卡已重排,让前端重新打开工作台归并。"""
    for unit in shoot or []:
        if isinstance(unit, dict) and int(unit.get("index", -1) or -1) == index:
            return unit
    raise HTTPException(
        status_code=404,
        detail="这个段没在工作台里,刷新一下让工作台跟新手卡对齐。",
    )


def is_owned_shoot_rel(namespace: str, owner_id: int, rel: str) -> bool:
    """校验上传参考图路径归属当前资源目录,阻断客户端注入他人路径越权读/删。"""
    prefix = f"{namespace}/{int(owner_id)}/"
    if not rel.startswith(prefix):
        return False
    try:
        storage.resolve(rel)
    except storage.UploadError:
        return False
    return True


def clean_shoot_refs(refs, namespace: str, owner_id: int) -> list[dict]:
    """整卡回传时收敛 ref_images:只留合法形态;upload 路径强制校验归属本目录。"""
    out: list[dict] = []
    for r in refs or []:
        if not isinstance(r, dict):
            continue
        kind = r.get("kind")
        src = str(r.get("src") or "")
        if kind == "upload":
            if not is_owned_shoot_rel(namespace, owner_id, src):
                continue
        elif kind == "url":
            if not src.startswith(("http://", "https://")):
                continue
        else:
            continue
        out.append({"kind": kind, "src": src, "note": clip(r.get("note"), 100)})
    return out


def clean_shoot_units(units, namespace: str, owner_id: int) -> list[dict]:
    """整卡回传时归一化:收敛字段类型与长度,不信任客户端塞过来的任意结构。"""
    cleaned: list[dict] = []
    for u in units or []:
        if not isinstance(u, dict):
            continue
        try:
            index = int(u.get("index", 0) or 0)
        except (TypeError, ValueError):  # 下标非数字:该条不入清单,不影响其余条目
            continue
        cleaned.append({
            "index": index,
            "start_s": int(u.get("start_s", 0) or 0),
            "end_s": int(u.get("end_s", 0) or 0),
            "duration_s": int(u.get("duration_s", 0) or 0),
            "over_limit": bool(u.get("over_limit")),
            "subtitle": str(u.get("subtitle") or ""),
            "shot_seqs": list(u.get("shot_seqs") or []),
            "scenes": list(u.get("scenes") or []),
            "ref_images": clean_shoot_refs(u.get("ref_images"), namespace, owner_id),
            "done": bool(u.get("done")),
            "result_link": clip(u.get("result_link"), 500),
            "note": clip(u.get("note"), 500),
        })
    return cleaned


def upload_shoot_ref(
    db: Session,
    row,
    index: int,
    data: bytes,
    note: str,
    save_fn: Callable[[int, bytes, int], str],
) -> list[dict]:
    """保存上传的段参考图并原地挂到 shoot JSON 列表。"""
    unit = find_shoot_unit(row.shoot, index)
    if len(unit["ref_images"]) >= storage.MAX_REFS_PER_SEGMENT:
        raise HTTPException(
            status_code=400,
            detail=f"每段最多 {storage.MAX_REFS_PER_SEGMENT} 张参考图,先删掉一张再传。",
        )
    try:
        rel = save_fn(index, data, len(unit["ref_images"]))
    except storage.UploadError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    unit["ref_images"] = unit["ref_images"] + [
        {"kind": "upload", "src": rel, "note": clip(note, 100)}
    ]
    # 原地改了 shoot 里的嵌套结构,SQLAlchemy 的 JSON 列不会自动标记 dirty
    flag_modified(row, "shoot")
    db.commit()
    return row.shoot


def link_shoot_ref(db: Session, row, index: int, url: str, note: str) -> list[dict]:
    """给一段贴一张参考图外链并保存。"""
    unit = find_shoot_unit(row.shoot, index)
    if len(unit["ref_images"]) >= storage.MAX_REFS_PER_SEGMENT:
        raise HTTPException(
            status_code=400,
            detail=f"每段最多 {storage.MAX_REFS_PER_SEGMENT} 张参考图,先删掉一张再贴。",
        )
    clean_url = clip(url, 500)
    if not clean_url.startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail="请填 http/https 开头的图片地址。")
    unit["ref_images"] = unit["ref_images"] + [
        {"kind": "url", "src": clean_url, "note": clip(note, 100)}
    ]
    flag_modified(row, "shoot")
    db.commit()
    return row.shoot


def delete_shoot_ref(
    db: Session, row, index: int, img_index: int, namespace: str, owner_id: int
) -> list[dict]:
    """删一段的一张参考图(仅归属本目录的上传文件连磁盘一起删)。"""
    unit = find_shoot_unit(row.shoot, index)
    refs = unit["ref_images"]
    if not 0 <= img_index < len(refs):
        raise HTTPException(status_code=404, detail="这张参考图不存在。")
    gone = refs.pop(img_index)
    if gone["kind"] == "upload" and is_owned_shoot_rel(
        namespace, owner_id, str(gone.get("src") or "")
    ):
        storage.delete(gone["src"])
    flag_modified(row, "shoot")
    db.commit()
    return row.shoot


def read_shoot_ref(
    row, index: int, img_index: int, namespace: str, owner_id: int
) -> Response:
    """读一段上传的参考图(带目录归属与路径穿越校验)。"""
    unit = find_shoot_unit(row.shoot, index)
    refs = unit["ref_images"]
    if not 0 <= img_index < len(refs) or refs[img_index]["kind"] != "upload":
        raise HTTPException(status_code=404, detail="这张参考图不存在。")
    rel = str(refs[img_index].get("src") or "")
    if not is_owned_shoot_rel(namespace, owner_id, rel):
        raise HTTPException(status_code=404, detail="这张参考图不存在。")
    try:
        path = storage.resolve(rel)
    except storage.UploadError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    if not path.is_file():
        raise HTTPException(status_code=404, detail="参考图文件已丢失。")
    return Response(
        content=path.read_bytes(), media_type=storage.content_type_of(rel)
    )
