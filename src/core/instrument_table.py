# -*- coding: utf-8 -*-
"""
內建的樂器對照：每種樂器的中文全名、英文，與譜上也會寫成什麼

譜庫的「樂器對照」工作表沒有寫的照這裡（core/instrument_book.py 合起來）；人改過的以工作表為準。內容與例外照 docs/notes/ui-needs.md 第 21 項：
- 不同的樂器各寫各的：革胡不是大提琴，高笛、中笛、低笛是作曲家留給演奏者選的，不等於梆笛、曲笛、新笛
- 「加鍵」只標少見的那一種：次中音、低音嗩吶本來就只有加鍵的，高音嗩吶以傳統的為常態。中音嗩吶那一首有傳統的才都標，
  規則在 core/instrument_book.py

英文查過才寫，查不到的留空，寫英文時照中文：
- 國樂器的笛、笙、嗩吶、革胡、三弦，與 Keyed／Traditional：香港中樂團《樂器音域表》
  （https://www.hkco.org，uploads/docs/682542ced6d771.pdf）
- 簫、笛子、中音笙、板胡、箜篌、古箏、低音革胡：Wikipedia〈Chinese orchestra〉
- 西樂器：原本的預設編制，與香港教育局《音樂科常用英漢辭彙》（glossary-music-eng-chi-2023.pdf）。鐵琴在不同的譯名表是
  Vibraphone 也是 Glockenspiel，不寫

使用範例：
    from core.instrument_table import KNOWN_INSTRUMENTS
    {known.name: known.english for known in KNOWN_INSTRUMENTS}["梆笛"]      # Bangdi
"""
from dataclasses import dataclass
from typing import Tuple


@dataclass(frozen=True)
class KnownInstrument:
    """一種樂器

    Attributes:
        name: 中文全名
        english: 英文全名；沒有查到的是空字串
        other_english: 另外的英文全名
        short: 簡稱與其他的寫法
    """
    name: str
    english: str = ""
    other_english: Tuple[str, ...] = ()
    short: Tuple[str, ...] = ()

    @property
    def aliases(self) -> Tuple[str, ...]:
        """譜上也會寫成什麼"""
        return (*self.short, *self.other_english)


def _known(name: str, english: str = "", *short: str, also: Tuple[str, ...] = ()) -> KnownInstrument:
    """表上的一列"""
    return KnownInstrument(name, english, also, short)


KNOWN_INSTRUMENTS: Tuple[KnownInstrument, ...] = (
    _known("短笛", "Piccolo"),
    _known("梆笛", "Bangdi", "b.di"),
    _known("曲笛", "Qudi", "q.di"),
    _known("新笛", "Xindi", "x.di"),
    _known("高笛"),
    _known("中笛"),
    _known("低笛"),
    _known("笛子", "Dizi"),
    _known("簫", "Xiao"),
    _known("高音笙", "Soprano Sheng", "高笙", "s.sheng"),
    _known("中音笙", "Alto Sheng", "中笙", "a.sheng"),
    _known("低音笙", "Bass Sheng", "低笙", "b.sheng"),
    _known("高音嗩吶", "Soprano Suona", "高嗩", "s.suona", "傳統高音嗩吶", "傳統高嗩"),
    _known("加鍵高音嗩吶", "Keyed Soprano Suona", "加鍵高嗩"),
    _known("中音嗩吶", "Alto Suona", "中嗩", "a.suona", "加鍵中音嗩吶", "加鍵中嗩"),
    _known("傳統中音嗩吶", "Traditional Alto Suona", "傳統中嗩"),
    _known("次中音嗩吶", "Tenor Suona", "次中嗩", "加鍵次中音嗩吶", "加鍵次中嗩"),
    _known("低音嗩吶", "Bass Suona", "低嗩", "加鍵低音嗩吶", "加鍵低嗩"),
    _known("揚琴", "Yangqin", "y.qin"),
    _known("柳琴", "Liuqin", "l.qin"),
    _known("琵琶", "Pipa"),
    _known("中阮", "Zhongruan", "z.ruan"),
    _known("大阮", "Daruan", "d.ruan"),
    _known("三弦", "Sanxian"),
    _known("古箏", "Guzheng", "箏", "zheng"),
    _known("箜篌", "Konghou"),
    _known("豎琴", "Harp"),
    _known("定音鼓", "Timpani", "TIMP"),
    _known("擊樂", "Percussion", "打擊", "perc"),
    _known("高胡", "Gaohu", "g.hu"),
    _known("二胡", "Erhu"),
    _known("中胡", "Zhonghu", "z.hu"),
    _known("板胡", "Banhu"),
    _known("大提琴", "Cello", also=("Violoncello",)),
    _known("低音提琴", "Double Bass", "低音大提琴", "BASS", also=("Contrabass", "String Bass")),
    _known("革胡", "Gehu"),
    _known("倍革胡", "Bass Gehu", "低革胡", "低音革胡"),
    _known("長笛", "Flute"),
    _known("雙簧管", "Oboe"),
    _known("英國管", "English Horn", also=("Cor Anglais",)),
    _known("單簧管", "Clarinet", "Clarinet in Bb"),
    _known("低音單簧管", "Bass Clarinet"),
    _known("低音管", "Bassoon"),
    _known("倍低音管", "Contrabassoon"),
    _known("中音薩克斯風", "Alto Saxophone"),
    _known("次中音薩克斯風", "Tenor Saxophone"),
    _known("上低音薩克斯風", "Baritone Saxophone"),
    _known("法國號", "Horn", "Horn in F", also=("French Horn",)),
    _known("小號", "Trumpet", "Trumpet in Bb"),
    _known("長號", "Trombone"),
    _known("低音長號", "Bass Trombone"),
    _known("上低音號", "Euphonium"),
    _known("低音號", "Tuba"),
    _known("木琴", "Xylophone"),
    _known("鐵琴"),
    _known("鐘琴", "Glockenspiel"),
    _known("鋼琴", "Piano"),
    _known("鋼片琴", "Celesta"),
    _known("管風琴", "Organ"),
    _known("小提琴", "Violin"),
    _known("中提琴", "Viola"),
)
