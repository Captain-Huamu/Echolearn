"""OCR 字幕带自适配与常驻文字过滤单测（用户反馈问题 2，合成数据）。"""

from app.services.subtitle.ocr import (
    Detection,
    choose_subtitle_zone,
    detect_subtitle_zone,
    filter_detections,
    filter_persistent_texts,
    score_zone_candidates,
)


def _det(text: str, y: float, ts: float, conf: float = 0.9) -> Detection:
    return Detection(text=text, confidence=conf, x_center=0.5, y_center=y, timestamp=ts)


class TestZoneDetection:
    def test_bottom_subtitle_zone_detected(self):
        """底部区域文字持续出现且内容变化 → 识别为字幕带。"""
        zh_texts = ["今天我们来聊领导力", "最关键的品质是什么", "同理心非常重要", "罗伯特迪尔茨说", " NLP 大师的研究", "构建完整理论体系"]
        probes = []
        for p in range(6):  # 6 个探测帧
            probes.append([
                _det("视频大标题", 0.10, ts=p * 8.0),      # 顶部常驻标题
                _det(zh_texts[p], 0.90, ts=p * 8.0),        # 底部变化的字幕（内容差异大）
            ])
        zone = detect_subtitle_zone(probes)
        assert zone is not None
        assert zone[0] > 0.7  # 字幕带在底部

    def test_top_subtitle_zone_detected(self):
        """字幕在顶部时也能识别（位置自适配）。"""
        en_texts = ["welcome to the show", "today we discuss", "an important topic", "let us begin now", "first of all", "thank you all"]
        probes = [
            [_det(en_texts[p], 0.08, ts=p * 8.0), _det("固定广告条文字", 0.95, ts=p * 8.0)]
            for p in range(6)
        ]
        zone = detect_subtitle_zone(probes)
        assert zone is not None
        assert zone[1] < 0.3  # 字幕带在顶部

    def test_no_zone_when_only_static_text(self):
        """只有常驻文字（内容不变化）→ 无字幕带，退回全帧。"""
        probes = [[_det("永远不变的标题", 0.1, ts=p * 8.0)] for p in range(6)]
        assert detect_subtitle_zone(probes) is None

    def test_no_zone_when_sparse(self):
        """文字出现太稀疏（<30% 探测帧）→ 无字幕带。"""
        probes = [[_det(f"偶尔出现{p}", 0.9, ts=p * 8.0)] if p % 4 == 0 else [] for p in range(8)]
        assert detect_subtitle_zone(probes) is None

    def test_too_few_probes(self):
        assert detect_subtitle_zone([[_det("x 句", 0.9, ts=0)]]) is None


class TestPersistentFilter:
    def test_persistent_ad_removed(self):
        """同一位置同文本覆盖 >60% 帧 → 常驻元素剔除。"""
        total = 10
        dets = [_det("品牌广告 slogan", y=0.95, ts=t) for t in range(9)]  # 9/10 帧
        dets += [_det(f"字幕句子 {t}", y=0.85, ts=float(t)) for t in range(10)]
        out = filter_persistent_texts(dets, total)
        assert all(d.text != "品牌广告 slogan" for d in out)
        assert any(d.text.startswith("字幕句子") for d in out)

    def test_similar_text_same_position_persistent(self):
        """高度相似（≥0.92）的文本（OCR 空格抖动）算同一常驻元素。"""
        dets = [_det("频道名称ABC", y=0.05, ts=0.0), _det("频道名称 ABC", y=0.051, ts=1.0),
                _det("频道名称ABC", y=0.05, ts=2.0), _det("频道名称 ABC", y=0.05, ts=3.0)]
        out = filter_persistent_texts(dets, total_frames=5)  # 4/5 = 80% > 60%
        assert out == []

    def test_single_char_difference_not_persistent(self):
        """内容相近但不同的字幕句（相似度 <0.92）不会被误删。"""
        dets = [_det("频道名称 ABC", y=0.05, ts=0.0), _det("频道名称 ABc", y=0.05, ts=1.0),
                _det("频道名称 ABD", y=0.05, ts=2.0)]
        out = filter_persistent_texts(dets, total_frames=4)
        assert len(out) == 3

    def test_real_subtitle_kept(self):
        """真字幕（内容随时间变化）不会被误删：每个文本只出现少数帧。"""
        dets = []
        for s in range(5):  # 5 个字幕行，每行 2 帧
            dets += [_det(f"第{s}句字幕", y=0.9, ts=s * 2.0), _det(f"第{s}句字幕", y=0.9, ts=s * 2.0 + 0.8)]
        out = filter_persistent_texts(dets, total_frames=10)  # 每行覆盖 2/10=20%
        assert len(out) == 10

    def test_zero_frames_safe(self):
        assert filter_persistent_texts([_det("x 文本", 0.9, 0.0)], 0) != []


class TestFilterWithRegion:
    def test_region_range(self):
        dets = [_det("top text", y=0.1, ts=0), _det("bottom text", y=0.9, ts=0)]
        out = filter_detections(dets, region=(0.8, 1.0))
        assert [d.text for d in out] == ["bottom text"]

    def test_region_disabled(self):
        dets = [_det("anywhere text", y=0.1, ts=0)]
        assert len(filter_detections(dets, apply_region=False)) == 1

    def test_default_bottom_rule_compatible(self):
        """不传参时保持旧的「下 20%」行为（兼容既有调用/测试）。"""
        dets = [_det("top text", y=0.1, ts=0), _det("bottom text", y=0.9, ts=0)]
        out = filter_detections(dets)
        assert [d.text for d in out] == ["bottom text"]


class TestMultiZoneStrategy:
    _TOP_UNIQUE = [
        "alpha river", "beta mountain", "gamma city",
        "delta forest", "epsilon valley", "zeta harbor",
    ]
    _BOTTOM_UNIQUE = [
        "river alpha", "mountain beta", "city gamma",
        "forest delta", "valley epsilon", "harbor zeta",
    ]

    def _probes(self, top_score: int = 6, bottom_score: int = 3):
        top = self._TOP_UNIQUE[:top_score] if top_score == 6 else [
            self._TOP_UNIQUE[i % top_score] for i in range(6)
        ]
        bottom = self._BOTTOM_UNIQUE[:bottom_score] if bottom_score == 6 else [
            self._BOTTOM_UNIQUE[i % bottom_score] for i in range(6)
        ]
        return [
            [_det(top[i], 0.1, ts=i), _det(bottom[i], 0.9, ts=i)]
            for i in range(6)
        ]

    def test_multi_zone_scores_pick_sustained_changing_zone(self):
        """顶部字幕有停留且变化，胜过每帧都换的底部滚动正文。"""
        probes = self._probes(top_score=3, bottom_score=6)
        candidates = score_zone_candidates(probes)
        assert len(candidates) == 2
        assert candidates[0]["avg_duration"] > candidates[1]["avg_duration"]
        zone = detect_subtitle_zone(probes)
        assert zone is not None and zone[1] < 0.3

    def test_reverse_multi_zone_picks_bottom(self):
        """底部区域更像字幕（有停留且变化）时选底部，而不是固定偏向顶部。"""
        probes = self._probes(top_score=6, bottom_score=3)
        zone = detect_subtitle_zone(probes)
        assert zone is not None and zone[0] > 0.7

    def test_same_score_multi_zone_stays_unclear(self):
        probes = self._probes(top_score=3, bottom_score=3)
        assert detect_subtitle_zone(probes) is None

    def test_configured_zone_strategy(self):
        probes = self._probes(top_score=3, bottom_score=6)
        assert choose_subtitle_zone(probes, "top") == (0.0, 0.35)
        assert choose_subtitle_zone(probes, "bottom") == (0.65, 1.0)
        assert choose_subtitle_zone(probes, "full") is None
        assert choose_subtitle_zone(probes, "auto")[1] < 0.3
