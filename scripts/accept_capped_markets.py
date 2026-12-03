"""Run both contract types for each Phoenix market through the trade API logic on public devnet."""

import argparse
import base64
import json
import time
from pathlib import Path
from types import SimpleNamespace

from solana.rpc.types import TxOpts
from solders.signature import Signature
from solders.system_program import TransferParams, transfer
from solders.transaction import Transaction
from solders.transaction_status import TransactionConfirmationStatus
from spl.token.instructions import get_associated_token_address

from api.routes.capped import Ticket, market, prepare
from engine.capped_maker import actor, issue_test_cash, load_key, send, tick
from exchange.capped_options import ASSETS
from exchange.covered_market import listings, read_pool


def run(args):
    m = market()
    payer, maker, publisher = (
        load_key(args.payer),
        load_key(args.keys / "maker.json"),
        load_key(args.keys / "publisher.json"),
    )
    buyer = actor(args.keys, "browser-buyer" if args.prepare_browser else "acceptance-buyer")
    owner = buyer.pubkey()
    if m.rpc.get_balance(owner).value < 5_000_000:
        send(
            m.rpc,
            payer,
            [
                transfer(
                    TransferParams(from_pubkey=payer.pubkey(), to_pubkey=owner, lamports=50_000_000)
                )
            ],
        )
    if not m.rpc.get_account_info(get_associated_token_address(owner, m.client.mint)).value:
        issue_test_cash(
            SimpleNamespace(
                wallet=str(owner), units=50 if args.prepare_browser else 100000, **vars(args)
            )
        )
    if args.prepare_browser:
        print("Devnet browser wallet", owner)
        return
    path = args.keys / "acceptance-receipts.json"
    journal = json.loads(path.read_text()) if path.exists() else {}

    def save():
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(journal, indent=2))
        tmp.replace(path)

    def trade(name, t):
        if name not in journal:
            ticket = prepare(t)
            tx = Transaction.from_bytes(base64.b64decode(ticket["transaction"]))
            tx.partial_sign([buyer], tx.message.recent_blockhash)
            journal[name] = {
                "signature": str(tx.signatures[0]),
                "series": t.series,
                "position": ticket["position"],
                "wire": base64.b64encode(bytes(tx)).decode(),
            }
            save()
        entry = journal[name]
        sig = Signature.from_string(entry["signature"])
        status = m.rpc.get_signature_statuses([sig], search_transaction_history=True).value[0]
        if not status:
            m.rpc.send_raw_transaction(
                base64.b64decode(entry["wire"]),
                opts=TxOpts(skip_preflight=False, preflight_commitment="confirmed"),
            )
            status = m.rpc.confirm_transaction(
                sig, commitment="confirmed", sleep_seconds=1.4
            ).value[0]
        if not status or status.err:
            raise RuntimeError(f"{name} failed {sig}")
        print(name, sig, flush=True)
        return entry["position"]

    cache = {}
    for symbol in ASSETS:
        for kind in ("call", "put"):
            if symbol == "SOL" and kind in listings(m):
                label = f"SOL-covered-{kind}"
                pool = read_pool(m, kind)
                entry = journal.get(label + "-open")
                if entry:
                    s = pool.series[entry["series"]]
                else:
                    candidates = [row for row in pool.series.values() if pool.capacity(row)]
                    if not candidates:
                        raise RuntimeError(f"No funded, fresh SOL {kind} quotes")
                    s = min(candidates, key=lambda row: abs(row.spot - row.strike))
            else:
                label = f"{symbol}-{kind}"
                if label + "-close" not in journal:
                    tick(m, payer, maker, publisher, cache, [symbol])
                rows = m.snapshot()[3]
                s = next(s for s in rows if s.symbol == symbol and bool(s.cap) == (kind == "call"))
            t = Ticket(wallet=str(owner), series=s.address, quantity=1, revision=s.revision)
            p = trade(label + "-open", t)
            trade(label + "-close", t.model_copy(update={"position": p}))
    signatures = [Signature.from_string(r["signature"]) for r in journal.values()]
    for _ in range(30):
        statuses = m.rpc.get_signature_statuses(signatures, search_transaction_history=True).value
        if all(
            s and not s.err and s.confirmation_status == TransactionConfirmationStatus.Finalized
            for s in statuses
        ):
            assert not m.positions(owner)
            for spec in listings(m).values():
                assert not m.positions(owner, series_keys=spec["series"])
            print("Finalized", len(statuses), flush=True)
            return
        time.sleep(2)
    raise RuntimeError("Finality pending")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--payer", required=True, type=Path)
    parser.add_argument("--keys", type=Path, default=Path(".keys/phoenix-maker"))
    parser.add_argument(
        "--prepare-browser",
        action="store_true",
        help="Prepare the separate wallet used by the browser acceptance test",
    )
    run(parser.parse_args())
