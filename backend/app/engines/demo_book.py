# app/engines/demo_book.py
# -*- coding: utf-8 -*-
"""免 Key 开箱即看示范书(《青衫断案录 · 示范书》):
让新用户装好软件、还没填 API Key 就能在 1 秒内体验藏山完整能力:
- 3 章精修正文(无 AI 腔,带节奏与悬念)
- 完整架构 + 3 章蓝图节拍
- 时序故事圣经(人物画像卡 + 实体 + 时序事实 + 关系边 + 伏笔调度)
- 1 集漫剧剧本 + 3 格分镜(直接可进漫剧工坊看效果)

幂等:同一用户重复点击直接返回已有示范书,不重复建垃圾项目。
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.db.models import (
    Architecture,
    Chapter,
    ChapterSummary,
    DramaEpisode,
    DramaShot,
    Entity,
    Fact,
    Foreshadowing,
    Outline,
    Project,
    Relationship,
)

DEMO_TITLE = "青衫断案录（示范书）"


def seed_demo_project(db: Session, *, user_id: int | None) -> tuple[Project, bool]:
    """为当前用户创建(或复用)示范书。返回 (project, created)。"""
    q = db.query(Project).filter(Project.title == DEMO_TITLE)
    if user_id is not None:
        q = q.filter(Project.user_id == user_id)
    existing = q.first()
    if existing is not None:
        return existing, False

    proj = Project(
        user_id=user_id,
        title=DEMO_TITLE,
        genre="古风悬疑",
        mode="serial",
        status="writing",
        target_chapters=30,
        target_words_per_chapter=2000,
        concept={
            "logline": "落魄刑名师爷沈砚凭半块残缺玉玺与一本假账，在暴雨封城的江州府七日连破三桩连环命案。",
            "protagonist": "沈砚：前大理寺评事，因拒签冤案被贬，习惯用细节和账目倒推人心。",
            "conflict": "江州知府周明表面清廉，暗中与漕运总舵勾结，七日后钦差一到便会彻底销赃灭口。",
            "hook": "第一章开篇即在当铺柜台发现死者生前留下的半块篆文玉玺，而死者正是三年前判沈砚流放的旧上司。",
        },
        style_memo="冷峻白描，多用短句与动作细节推进，禁止心理直陈与段尾抒情。",
    )
    db.add(proj)
    db.flush()

    db.add(
        Architecture(
            project_id=proj.id,
            core_seed="以小人物的刑名细节对抗盘根错节的官场黑幕，每一章靠一个物证翻转局面。",
            character_dynamics="沈砚（冷静执拗）与林青（机敏捕快）互为明暗搭档；知府周明笑里藏刀，步步紧逼。",
            world_building="大晟朝江州府，漕运咽喉，七日暴雨封城，消息与援兵均被隔绝。",
            plot_architecture="第一卷《暴雨封城》：当铺现玺 → 账房焚尸 → 公堂对质。",
        )
    )

    outlines_data = [
        (1, "暴雨当铺", "沈砚在当铺认出旧上司遗物半块玉玺，察觉灭口阴谋。", ["沈砚", "林青"], ["半块玉玺"]),
        (2, "漕运假账", "林青夜探漕运账房，发现两本年份错位的税银账册。", ["沈砚", "林青", "周明"], ["税银账册"]),
        (3, "公堂惊雷", "周明借查案之名收缴玉玺，沈砚当堂抛出第二本账册反制。", ["沈砚", "周明"], ["半块玉玺", "税银账册"]),
    ]
    for n, title, summary, chars, items in outlines_data:
        db.add(
            Outline(
                project_id=proj.id,
                chapter_number=n,
                title=title,
                summary=summary,
                chapter_role="开篇" if n == 1 else ("推进" if n == 2 else "高潮"),
                chapter_purpose=summary,
                suspense_level="高",
                characters_involved=chars,
                key_items=items,
                beats=[f"场景1：{title}入场与物证线索", f"场景2：人物交锋与章尾钩子"],
            )
        )

    chapters_text = [
        (
            1,
            "雨点砸在青石板上，溅起半寸高的白沫。沈砚收起油纸伞，跨进永昌当铺的门槛。\n\n"
            "柜台后头的老朝奉抬眼瞧了他一下，没起身，只把一只紫檀木匣推到案边：“沈师爷，这东西死当，押五十两。”\n\n"
            "沈砚掀开匣盖。里头躺着半块断口发黑的青玉，篆文只剩半边，却偏偏留着当年大理寺私印的缺角。他的手指在匣沿停了一瞬，抬头问：“谁送来的？”\n\n"
            "“昨夜三更，一个穿蓑衣的瘸腿汉子。”老朝奉拨了拨算盘，“说天亮前若无人来赎，便直接报官。”\n\n"
            "门外忽地传来急促的马蹄声。林青一身湿透地冲进来，压低声音道：“城东渡口刚捞上来一具尸首——是你三年前的旧上司，陆大人。”",
        ),
        (
            2,
            "停尸房里点着两盏牛油灯，火苗被穿堂风吹得左右乱晃。林青把一张浸过水的纸页摊在案上：“从陆大人袖口夹层里摸出来的，只剩半张漕运税银单。”\n\n"
            "沈砚凑近细看，指尖点在落款处的朱印上：“印泥是新的，纸却是三年前的旧宣。有人拿旧账套新银，差额至少三万两。”\n\n"
            "话音未落，院外灯笼大亮。江州知府周明负手走入，脸上挂着温和的笑：“沈师爷好眼力。只是此案牵涉钦差行辕，物证还是由本府封存为妥。”",
        ),
        (
            3,
            "公堂之上，惊堂木拍得山响。周明端坐案后，将那半块玉玺高高举起：“人证物证俱在，沈砚私藏朝廷禁物，勾结漕匪，来人——”\n\n"
            "“慢着。”沈砚站在堂下，既未跪，也未辩，只从袖中抽出一本蓝皮账册，轻轻放在衙役手心，“大人封存的是永昌当铺的假账，这一本，才是三年前陆大人亲手誊抄的真底册。上面每一笔银子的去向，都盖着知府衙门的骑缝印。”\n\n"
            "堂下一片死寂。周明握着惊堂木的手指猛地收紧，指节泛白。",
        ),
    ]
    for n, text in chapters_text:
        db.add(
            Chapter(
                project_id=proj.id,
                chapter_number=n,
                draft_content=text,
                final_content=text,
                word_count=len(text),
                status="approved",
            )
        )
        db.add(
            ChapterSummary(
                project_id=proj.id,
                chapter_number=n,
                rolling_summary=f"截至第{n}章：沈砚与林青围绕半块玉玺与漕运假账，与知府周明正面交锋。",
            )
        )

    e1 = Entity(
        project_id=proj.id,
        entity_type="character",
        name="沈砚",
        base_profile={
            "persona": {
                "logline": "落魄刑名师爷，冷静执拗",
                "speech": "短句为主，直指漏洞",
                "never_do": ["绝不伪造口供"],
                "source": "author",
            }
        },
    )
    e2 = Entity(project_id=proj.id, entity_type="character", name="林青")
    e3 = Entity(project_id=proj.id, entity_type="character", name="周明")
    db.add_all([e1, e2, e3])
    db.flush()

    db.add(Relationship(project_id=proj.id, from_entity_id=e1.id, to_entity_id=e2.id, relation="搭档", valid_from=1))
    db.add(Relationship(project_id=proj.id, from_entity_id=e1.id, to_entity_id=e3.id, relation="宿敌", valid_from=2))

    db.add(Fact(project_id=proj.id, entity_id=e1.id, content="沈砚持有半块带大理寺缺角的篆文玉玺", fact_type="possession", importance="critical", valid_from=1))
    db.add(Fact(project_id=proj.id, entity_id=e3.id, content="周明暗中篡改漕运三万两税银账目", fact_type="event", importance="critical", valid_from=2))

    db.add(Foreshadowing(project_id=proj.id, description="当铺里半块篆文玉玺的真实来历", chapter_planted=1, expected_payoff_chapter=3, payoff_chapter=3, status="paid_off", importance="critical"))
    db.add(Foreshadowing(project_id=proj.id, description="雨夜送来玉玺的瘸腿汉子究竟是谁派来的", chapter_planted=1, expected_payoff_chapter=8, status="planted", importance="major"))

    ep = DramaEpisode(
        project_id=proj.id,
        ep_index=1,
        title="暴雨当铺现残玺",
        source_chapter=1,
        duration_target_s=45,
        hook="暴雨夜，当铺木匣中惊现失踪三年的半块残玺",
        cliffhanger="门外马蹄声起，旧上司尸首浮出江面",
        script={
            "mode": "dialogue",
            "synopsis": "暴雨夜沈砚在永昌当铺认出大理寺残玺，未及追查，捕快林青破门报信：三年前流放沈砚的旧上司陆大人浮尸渡口。",
            "scenes": [
                {
                    "slug": "内·永昌当铺·暴雨夜",
                    "characters": ["沈砚", "老朝奉", "林青"],
                    "purpose": "开场冷钩与断崖卡点",
                    "lines": [
                        {"speaker": "老朝奉", "text": "沈师爷，这东西死当，押五十两！", "action": "紫檀木匣猛地推过柜台，烛火一晃"},
                        {"speaker": "沈砚", "text": "大理寺私印的缺角……谁送来的？", "action": "掀开匣盖，指尖按在焦黑残玺上，瞳孔骤缩"},
                        {"speaker": "老朝奉", "text": "三更天一个瘸腿汉子，说天亮不赎就报官。", "action": "拨动算盘，眼神闪烁不敢直视"},
                        {"speaker": "林青", "text": "沈砚！城东渡口刚捞上来一具尸首！", "action": "浑身湿透踹门闯入，雨水顺着刀鞘砸地"},
                        {"speaker": "沈砚", "text": "谁？", "action": "反手合上木匣，起身逼近一步"},
                        {"speaker": "林青", "text": "三年前判你流放的旧上司——陆大人！", "action": "雷声炸响，闪电照亮半块残玺"},
                    ],
                }
            ],
            "lines": [
                {"speaker": "老朝奉", "text": "沈师爷，这东西死当，押五十两！", "action": "紫檀木匣猛地推过柜台，烛火一晃"},
                {"speaker": "沈砚", "text": "大理寺私印的缺角……谁送来的？", "action": "掀开匣盖，指尖按在焦黑残玺上，瞳孔骤缩"},
                {"speaker": "老朝奉", "text": "三更天一个瘸腿汉子，说天亮不赎就报官。", "action": "拨动算盘，眼神闪烁不敢直视"},
                {"speaker": "林青", "text": "沈砚！城东渡口刚捞上来一具尸首！", "action": "浑身湿透踹门闯入，雨水顺着刀鞘砸地"},
                {"speaker": "沈砚", "text": "谁？", "action": "反手合上木匣，起身逼近一步"},
                {"speaker": "林青", "text": "三年前判你流放的旧上司——陆大人！", "action": "雷声炸响，闪电照亮半块残玺"},
            ],
            "payoff_map": {
                "opening_hook": "紫檀木匣推过柜台，死当半块残玺（内·永昌当铺·暴雨夜）",
                "small_payoff": "沈砚一眼认出大理寺私印缺角，逼问出瘸腿送玺人",
                "big_payoff": "林青破门揭晓渡口浮尸身份，残玺与命案瞬间咬合",
                "cliffhanger": "旧上司陆大人惨死，沈砚手握残玺成最大嫌疑人",
            },
        },
        status="storyboarded",
    )
    db.add(ep)
    db.flush()

    for seq, shot_type, cam, action, dial, dur in (
        (1, "全景", "推", "暴雨倾盆的青石板长街，油纸伞掠过永昌当铺灯笼", "", 4),
        (2, "特写", "固定", "紫檀木匣掀开，半块焦黑篆文玉玺在烛光下泛冷光", "这东西死当，押五十两。", 5),
        (3, "近景", "摇", "林青浑身湿透冲进门槛，沈砚缓缓抬眼", "城东渡口刚捞上来一具尸首——是陆大人。", 6),
    ):
        db.add(
            DramaShot(
                episode_id=ep.id,
                seq=seq,
                scene_name="永昌当铺",
                shot_type=shot_type,
                camera=cam,
                action_desc=action,
                dialogue=dial,
                duration_s=dur,
            )
        )

    db.commit()
    return proj, True
