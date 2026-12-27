# -*- coding: utf-8 -*-
"""
轉到一半、還沒存成一份新譜的：哪個聲部的哪一份，按過哪幾下

連續轉好幾頁只存成一次（services/rotate_desk.py），這之前按過的一下一下記著，復原時一次拿掉一下。角度一律是順時針。

使用範例：
    draft = TurnDraft("t3", md5).pressed([0], TURN_LEFT)
    draft.angles          # {0: 270}
    draft.undone().angles # {}
"""
from dataclasses import dataclass, replace
from typing import Any, Dict, Iterable, Mapping, NamedTuple, Optional, Tuple

# 左轉、右轉各是順時針幾度；一圈幾度
TURN_LEFT, TURN_RIGHT, _WHOLE_TURN = 270, 90, 360


class Press(NamedTuple):
    """按了一下：哪幾頁（從 0 起算）各轉幾度"""
    pages: Tuple[int, ...]
    angle: int


@dataclass(frozen=True)
class TurnDraft:
    """轉到一半的一份

    Attributes:
        part_id: 分譜的編號
        md5: 從哪一份內容轉起
        presses: 按過的，依先後
        taken_back: 復原掉、還能重做的，最後復原的在最後面
    """
    part_id: str
    md5: str
    presses: Tuple[Press, ...] = ()
    taken_back: Tuple[Press, ...] = ()

    @property
    def angles(self) -> Dict[int, int]:
        """每一頁總共轉了幾度；轉回原本的不列"""
        return added_up({}, *self.presses)

    def pressed(self, pages: Iterable[int], angle: int) -> "TurnDraft":
        """再按一下；復原掉的就不能重做了"""
        return replace(self, presses=(*self.presses, Press(tuple(pages), angle)), taken_back=())

    def undone(self) -> "TurnDraft":
        """拿掉最後一下"""
        return replace(self, presses=self.presses[:-1], taken_back=(*self.taken_back, self.presses[-1]))

    def redone(self) -> "TurnDraft":
        """剛剛拿掉的那一下再做一次"""
        return replace(self, presses=(*self.presses, self.taken_back[-1]), taken_back=self.taken_back[:-1])


def added_up(before: Mapping[int, int], *presses: Press) -> Dict[int, int]:
    """原本轉了這些，又按了這幾下之後，每一頁總共轉了幾度；轉回原本的不列"""
    angles = dict(before)
    for pages, angle in presses:
        for page in pages:
            angles[page] = (angles.get(page, 0) + angle) % _WHOLE_TURN
    return {page: angle for page, angle in sorted(angles.items()) if angle}


def packed_turns(draft: Optional[TurnDraft]) -> Optional[Dict[str, Any]]:
    """存成 JSON 的樣子；沒有轉到一半的時為 None"""
    if draft is None or not draft.presses:
        return None
    return {"part_id": draft.part_id, "md5": draft.md5, "presses": [[list(each.pages), each.angle] for each in draft.presses]}


def unpacked_turns(stored: Optional[Mapping[str, Any]]) -> Optional[TurnDraft]:
    """從 JSON 讀回來

    Raises:
        ValueError、TypeError、KeyError: 讀不懂
    """
    if stored is None:
        return None
    presses = tuple(Press(tuple(int(page) for page in pages), int(angle)) for pages, angle in stored["presses"])
    if any(press.angle % 90 for press in presses):
        raise ValueError("not a quarter turn")
    return TurnDraft(str(stored["part_id"]), str(stored["md5"]), presses)
