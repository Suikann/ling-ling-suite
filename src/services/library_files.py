# -*- coding: utf-8 -*-
"""
Drive 上的一個檔或資料夾是不是這個譜庫的；要動它，先在這裡問

不在譜庫資料夾裡的都是人自己的：人在試算表上貼了自己資料夾的連結，或把泠靈傳的檔、建的資料夾搬走了。泠靈不丟、不改內容、不改名、不搬、
不放東西進去，也不從垃圾桶拿出來。只在這裡判斷。

在譜庫裡的是「樂譜」底下的，不管隔幾層；還有舊的泠靈直接放在根資料夾裡的版本的資料夾。根資料夾的其他地方（「雜項」、散著的檔、
別的資料夾裡的）是人的。「樂譜」照社團設定記的 ID 認，搬到哪裡都是。

人隨時會搬，所以每次動手之前都重新問，從它自己一層一層問到「樂譜」，不用稍早看過的。最後一次問與動手之間仍有空檔：平常是二到四個請求的
時間，搬檔時連要搬去的地方一起問，最多七個，換內容時還要加上傳那份 PDF 的時間。Drive 沒有「還在那裡才改」的寫法，那時候才搬走的
擋不住。達到用量上限、等一下再送的，等過之後從頭問起（CatalogService.in_one_go）。

使用範例：
    library = LibraryFiles()                                    # 一輪一個；只記得「樂譜」是哪一個
    library.act(service, file_id, edition_folders(state.rows), lambda file: service.trash_file(file.id))
"""
from typing import TYPE_CHECKING, Callable, Collection, FrozenSet, List, Optional, TypeVar

from core.catalog_constants import SHEET_EDITIONS
from core.catalog_errors import CatalogError, CatalogErrorKind
from core.catalog_models import DriveFile
from core.catalog_rows import Rows

if TYPE_CHECKING:
    from services.catalog_service import CatalogService

T = TypeVar("T")

# 往上最多看幾層
_DEPTH = 12
# 從垃圾桶拿回來一個檔最多拿幾次：它自己、裝它的每一層資料夾，都可能各別被丟掉
_NESTED_TRASH = 8


def edition_folders(rows: Rows) -> FrozenSet[str]:
    """版本登記的每一個資料夾"""
    return frozenset(row["drive_folder_id"] for row in rows[SHEET_EDITIONS].values() if row["drive_folder_id"])


class LibraryFiles:
    """這個譜庫的資料夾；可以在任何執行緒用

    以下的 editions 都是版本登記的資料夾（edition_folders）；剛從譜庫刪掉的也算的話，由呼叫端加進來。讀不到時都丟出 CatalogError。
    """

    def __init__(self, scores: Optional[str] = None, root: Optional[str] = None):
        """
        Args:
            scores: 「樂譜」的 Drive ID；還不知道時省略，用到時才問
            root: 譜庫根資料夾的 Drive ID；省略時照服務的
        """
        self._scores, self._root = scores, root
        self._taken_out: List[DriveFile] = []

    def taken_out(self) -> List[DriveFile]:
        """從垃圾桶拿回來的（revive），連同經過的每一層資料夾，不連同「樂譜」；拿過就不再給。都是拿回來之前的樣子（trashed）"""
        found, self._taken_out = self._taken_out, []
        return found

    def scores(self, service: "CatalogService") -> str:
        """「樂譜」的 Drive ID；沒有記時是空字串"""
        if self._scores is None:
            self._scores = service.known_scores_folder()
        return self._scores

    def file(self, service: "CatalogService", file_id: str) -> Optional[DriveFile]:
        """一個檔或資料夾現在的樣子；已經沒有時為 None。接著要問 holds 的用這個拿：「樂譜」是哪一個先問好，中間不隔著別的請求"""
        self.scores(service)
        return service.drive_file(file_id)

    def holds(self, service: "CatalogService", file: DriveFile, editions: Collection[str]) -> bool:
        """這個檔或資料夾現在是不是這個譜庫的；file 是剛剛才問到的樣子（file），上面的每一層都重新問"""
        return self._up(service, file, editions) is not None

    def place(self, service: "CatalogService", file: DriveFile, editions: Collection[str]) -> str:
        """一個檔在「樂譜」底下的哪個資料夾，給人看的：「春江花月夜/甲段」；不是這個譜庫的是空字串"""
        above = self._up(service, file, editions) or []
        return "/".join(each.name for each in reversed(above[1:]))

    def act(
        self, service: "CatalogService", file_id: str, editions: Collection[str], do: Callable[[DriveFile], T],
    ) -> Optional[T]:
        """要動一個檔，或要放東西進一個資料夾：重新問它現在在哪裡，是泠靈的才緊接著交給 do

        Args:
            service: 接好的服務
            file_id: 要動的，或要放東西進去的資料夾
            editions: 版本登記的資料夾
            do: 拿到它現在的樣子（可能在垃圾桶裡），馬上動手；達到用量上限時會從頭問起、再呼叫一次

        Returns:
            do 交出來的；是人自己的、已經沒有了時為 None
        """
        def attempt() -> Optional[T]:
            """問了就動"""
            file = self.file(service, file_id)
            return do(file) if file is not None and self.holds(service, file, editions) else None
        return service.in_one_go(attempt)

    def revive(self, service: "CatalogService", file_id: str, editions: Collection[str]) -> Optional[DriveFile]:
        """譜庫的一個檔或資料夾，在垃圾桶裡的先拿回來；回到原本的地方，連結不變

        上層的資料夾被丟掉的，拿回來的是那個資料夾：裡面的也都一起回來。

        Returns:
            不在垃圾桶裡的；是人自己的、已經清掉或拿不回來時為 None

        Raises:
            CatalogError: 讀不到；裝著整個譜庫的、人自己的資料夾被丟掉了也是（NOT_FOUND）：不替人拿出來，登記的照舊，等人拿回來再試
        """
        def attempt() -> List[DriveFile]:
            """它與上面的每一層，在垃圾桶裡的拿一個回來；不是譜庫的是空的"""
            file = self.file(service, file_id)
            above = self._up(service, file, editions) if file is not None else None
            if above and file.trashed:
                thrown = self._thrown(service, above)
                service.take_out_of_trash(thrown.id)
                self._taken_out += [
                    each for each in above if each.id != self._scores and (thrown.is_folder or each.id == thrown.id)
                ]
            return above or []
        try:
            for _attempt in range(_NESTED_TRASH):
                above = service.in_one_go(attempt)
                if not above or not above[0].trashed:
                    return above[0] if above else None
        except CatalogError as error:
            if error.kind not in (CatalogErrorKind.NOT_FOUND, CatalogErrorKind.NO_PERMISSION):
                raise
            return None
        raise CatalogError(CatalogErrorKind.NOT_FOUND, "the folder that holds the library is in the trash")

    def _up(self, service: "CatalogService", file: DriveFile, editions: Collection[str]) -> Optional[List[DriveFile]]:
        """它與上面的每一層，到「樂譜」或根資料夾的下一層為止；不是這個譜庫的是 None"""
        scores, root, found = self.scores(service), self._root_of(service), [file]
        for _level in range(_DEPTH):
            above = next(iter(file.parents), "")
            if file.id == scores or above and above == scores:
                return found
            if not above:
                return None
            if above == root:
                return found if file.is_folder and file.id in editions else None
            file = service.visible_file(above)
            if file is None:
                return None
            found.append(file)
        return None

    def _thrown(self, service: "CatalogService", found: List[DriveFile]) -> DriveFile:
        """在垃圾桶裡的一個檔與它上面的每一層（_up）：被丟掉的是哪一個。連「樂譜」、譜庫的根資料夾也在垃圾桶裡時是最上面的那一個，再上面的
        是人自己的，不看"""
        thrown = found[0]
        for each in found[1:]:
            if not each.trashed:
                return thrown
            thrown = each
        while thrown.id != self._root_of(service) and thrown.parents:
            above = service.visible_file(thrown.parents[0])
            if above is None or not above.trashed:
                break
            thrown = above
        return thrown

    def _root_of(self, service: "CatalogService") -> str:
        """譜庫根資料夾的 Drive ID"""
        return service.root_folder_id if self._root is None else self._root
