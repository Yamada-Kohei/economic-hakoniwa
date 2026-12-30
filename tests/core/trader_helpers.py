"""貿易の試験で使う商社の用意。"""

from hakoniwa_core import ledger
from hakoniwa_core.economy import Payer, funds
from hakoniwa_core.market import auction
from hakoniwa_core.modules.market import MERCHANT, STORE, Book, Market, Party
from hakoniwa_core.trade import setup, traders_of
from hakoniwa_core.units import QUANTITY_SCALE, money_of


def ensure_trader(game, island, turn=None):
    """動いている商社を 1 社選ぶ。倒産などで 1 社もなければ、空いたマスで開業する。"""
    working = traders_of(island, game.config, turn)
    if working:
        return working[0]
    spot = setup._office_spot(island, game.defs, game.config)
    trader = setup.open_trader(island, game.defs, game.config, spot, None)
    assert trader is not None, "商社を置けるマスがない"
    return trader


def set_market(monkeypatch, island, trader, good, price, *, bids):
    """毎月、倉庫から 1 単位を price で売り、海外の商人が bids の（量、指値）で買う。
    その財のほかの注文は、試験で見る商社の売りだけ残す。板寄せと受け渡しはいつもどおり。"""
    original = Market._contract_orders
    offered = []

    def orders(market, here, ctx, books):
        original(market, here, ctx, books)
        if here is not island:
            return
        # 契約の注文まで出そろったところで、取り消す買いの取り置きを戻す。
        book = books.setdefault(good, Book())
        for _, buyer in book.buys:
            funds.release(island, buyer.payer, buyer.reserved)
        book.buys.clear()
        book.sells = [(o, p) for o, p in book.sells if p.facility is trader]
        offered.append(sum(o.quantity for o, p in book.sells if not p.clearance))
        seller = Party(STORE, ledger.GOV, Payer(ledger.GOV))
        book.sells.append((auction.Order(QUANTITY_SCALE, price), seller))
        for qty, limit in bids:
            buyer = Party(MERCHANT, MERCHANT, Payer(ledger.CB), reserved=money_of(limit, qty))
            funds.commit(island, buyer.payer, buyer.reserved)
            book.buys.append((auction.Order(qty, limit), buyer))

    monkeypatch.setattr(Market, "_contract_orders", orders)
    return offered
