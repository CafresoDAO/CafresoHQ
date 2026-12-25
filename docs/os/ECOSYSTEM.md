# How CafresoHQ fits with the rest

Four things, each with one job. This page says how they meet, what is built, and what is only planned. Nothing here is on mainnet yet unless it says so.

```
 your computer                                   the Internet Computer
┌──────────────────────────────┐               ┌────────────────────────────────────────┐
│ CafresoHQ (the office)       │   operator    │ your wallet (coworker_wallet)          │
│  coworkers work in rooms     │──────────────▶│  an account per coworker, limits,      │
│  doors ask you               │  asks, freezes│  lists, keys no computer holds         │
│  Wallets, Online             │               │        ▲ owner: you, and only you      │
│                              │   your own    │                                        │
│  your `icp` tool, signed in  │──────────────▶│ your apps (what Online puts there)     │
│  by you                      │   after a yes │                                        │
└──────────────┬───────────────┘               │ BankingBrave exchange, the ledgers     │
               │ lends its AIs (pairing)       └───────────────▲────────────────────────┘
               ▼                                               │ your own sign-in
        Obsidian.Computer, your desktop in a browser ──────────┘
```

## Who holds what

| | Holds | Never holds |
|---|---|---|
| You | The wallet (you are its owner), its limits and lists, every yes over a limit, your Internet Identity or `icp` sign-in | |
| The Internet Computer | The keys that sign payments, split across its computers (threshold ECDSA) | |
| CafresoHQ | One identity per coworker, made on your computer. It can ask the wallet for a payment from that coworker's account and freeze it | Your keys, your sign-ins, your money, the power to raise a limit or approve |
| A coworker | Nothing | Any identity at all. It asks the office |

## The pieces

**CafresoHQ, the office** (this repository). The chain piece is `cos/chain.py`, `cos/chain_wallet.py`, `cos/chain_online.py`, with the Wallets and Online apps.

- *Wallets.* Reads each coworker's account as the wallet shows it to that coworker's own identity (`ic_agent.py`). A payment goes: read the rules, ask you at the `spend` door, count it against the office's own limits (the trust piece, when it is there), then ask the wallet. A no at the door ends it before the wallet hears of it. The wallet checks its limits again by itself, so a payment over a limit waits there for you whatever the office did.
- *What only you can do.* Limits, tokens, destinations, letting a waiting payment through, unfreezing, the stock-token switch. For each, the office writes out the exact line for your own terminal and changes nothing itself. When your wallet has the change, the office notices and says so.
- *Online.* Lists what can go online: from the office's app records when it has them (`icp_apps.py`), otherwise projects with an `icp.yaml` in your folders. "Put online" asks the `publish` door, then runs your own `icp` tool. A project still in a coworker's room is listed and not put online from there. Cycles are read with your tool, with a warning before they run dry.

**The wallet canister** (`obsidian-computer`, `canisters/coworker_wallet`). One per member, an account per coworker. Holds ICRC tokens (ICP, ckBTC, ckETH, ckUSDC) in a ledger account per coworker, and has an address per coworker on Ethereum-like chains from a chain-key ECDSA key, sending through DFINITY's EVM RPC canister. Chains are your list; Robinhood Chain is added as a custom chain with the addresses you choose. Stock tokens are marked as such and cannot be moved by any coworker until you switch them on by name. That switch is off after install. Its README has the rules and the threat model.

**Obsidian.Computer.** Your desktop on the Internet Computer. It can borrow this office's AIs after you pair it (`desk.py`, on its own branch), and save an app you made there as a project here, which then shows in Online.

**BankingBrave.** The exchange inside Obsidian.Computer. You use it with your own wallet. Wallets and Online link to it; the office does not trade there.

## Built, and not

| | State |
|---|---|
| Wallet canister: accounts, limits, lists, freeze, region gate, ICRC payments, signing for other chains | Built. Tested on PocketIC with a real ICRC ledger and the test network's own chain-key ECDSA; other chains against a stand-in for the EVM RPC canister. Not deployed |
| Office reads wallets, payment through the door, freeze, owner's steps | Built. Tested end to end against the real canister on a local test network |
| Online: list, state, address, cycles, Put online with your `icp` tool | Built. Tested with the real tool on a local test network |
| Online through the office's app records (`icp_apps.py`) | Used when the office has them. That branch is not merged, so this path is written and not yet run |
| A coworker asking to pay from inside a job | `chain.pay(...)` is there for the runtime to call. No coworker has it as a tool yet |
| Reading balances on other chains | Read from a public server of that chain, for the screen only. Not tested against a live chain |
| Anything on mainnet | Nothing. No wallet is deployed, and no call that changes anything has been made |
| Making the wallet from inside the office | Not built, on purpose: whoever installs a canister controls it, so you install it with your own sign-in |
| Signing the owner's steps in a browser wallet (OISY, Internet Identity) instead of a terminal | Planned |
| Swaps on BankingBrave from a coworker's account | Planned. The exchange keeps balances per principal and all coworkers of one wallet share one |
| Topping up an app's cycles from a coworker's wallet in one press | Planned. Today a coworker can pay a "cycles" destination you listed |
| Showing apps you put online on your Obsidian.Computer desktop by themselves | Planned |

## To try it without spending anything

Start a test network with `icp network start`, install the wallet canister on it with your test identity as owner, and start the office with `CAFRESOHQ_ICP_NETWORK_URL` and `CAFRESOHQ_ICP_ROOT_KEY` set to that network (`icp network status` prints both) and `CAFRESOHQ_ICP_ENVIRONMENT=local`. `scripts/test_a_coworker_pays_from_its_wallet_only_after_your_yes.py` does exactly this.
