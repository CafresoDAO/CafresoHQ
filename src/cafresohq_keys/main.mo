// ──────────────────────────────────────────────────────────────────────────
// CafresoHQ — vetKeys vault key derivation canister
//
// Per-user encryption keys derived via ICP vetKeys (threshold BLS12-381).
// Each user's vault key is keyed on their Internet Identity principal, so:
//   • The same principal always derives the same key (cross-device)
//   • No single subnet node ever sees the plaintext key
//   • Only the holder of the matching transport private key can decrypt
//   • Even Anthony (canister controller) cannot recover a user's key
//
// Two endpoints:
//   • vault_public_key()                       query, free, returns BLS pubkey
//   • vault_encrypted_key(transport_pubkey)    update, ~26B cycles,
//     at most UNLOCKS_PER_DAY per principal and never out of SIGN_IN_RESERVE
//
// Cost model: one vault_encrypted_key call per browser session (cached in
// sessionStorage). Daily-active user ≈ $0.03/day, $1/month per user.
// ──────────────────────────────────────────────────────────────────────────

import Principal "mo:base/Principal";
import Text "mo:base/Text";
import Blob "mo:base/Blob";
import Cycles "mo:base/ExperimentalCycles";
import Error "mo:base/Error";
import Time "mo:base/Time";
import Int "mo:base/Int";
import Nat "mo:base/Nat";
import Nat8 "mo:base/Nat8";
import Nat32 "mo:base/Nat32";
import Char "mo:base/Char";
import Buffer "mo:base/Buffer";
import Array "mo:base/Array";
import Sha256 "Sha256";

actor CafresoHQKeys {

    // ── Management canister vetKD interface ────────────────────────────────
    // Production interface (verified empirically May 2026 — error msg from
    // mgmt canister explicitly required `context : blob` rather than the
    // older `derivation_path : vec blob`). Names match the current
    // IC interface spec: vetkd_public_key + vetkd_derive_key.
    type VetKDCurve = { #bls12_381_g2 };
    type VetKDKeyId = { curve : VetKDCurve; name : Text };

    type VetKDPublicKeyArgs = {
        canister_id : ?Principal;
        context : Blob;          // domain-separation tag (replaces derivation_path)
        key_id : VetKDKeyId;
    };

    type VetKDPublicKeyReply = {
        public_key : Blob;
    };

    type VetKDDeriveKeyArgs = {
        input : Blob;                  // per-user derivation seed (was derivation_id)
        context : Blob;                // domain-separation tag (was public_key_derivation_path)
        key_id : VetKDKeyId;
        transport_public_key : Blob;   // was encryption_public_key
    };

    type VetKDDeriveKeyReply = {
        encrypted_key : Blob;
    };

    let ic : actor {
        vetkd_public_key : (VetKDPublicKeyArgs) -> async VetKDPublicKeyReply;
        vetkd_derive_key : (VetKDDeriveKeyArgs) -> async VetKDDeriveKeyReply;
    } = actor "aaaaa-aa";

    // ── Configuration ──────────────────────────────────────────────────────
    // Production BLS key on mainnet. For local replica use "dfx_test_key".
    let KEY_NAME : Text = "key_1";

    // Domain-separation tag scoping this key family to the vault subsystem.
    // Future BYOK / messaging features should use distinct contexts so a
    // vault-key compromise can't widen blast radius.
    let VAULT_CONTEXT : Blob = Text.encodeUtf8("cafresohq-vault-v1");

    // vetkd_derive_encrypted_key cost on mainnet (subject to NNS proposals).
    let VETKD_CALL_CYCLES : Nat = 26_153_846_153;

    // ── Vault unlock limits ────────────────────────────────────────────────
    // On 2026-12-25 vault unlocks spent this canister down to 68 B cycles and
    // mintHqSession began failing with IC0207, so nobody could sign in.
    //
    // The browser keeps the key in sessionStorage, so a member spends one
    // unlock per new tab, not one per page.
    let UNLOCKS_PER_DAY : Nat = 12;
    let DAY_NS : Int = 86_400_000_000_000;

    // Kept back for sign-ins. A new principal is free to make, so the
    // per-member limit alone cannot protect the balance. Sign-in stops near
    // 69 B (~29 B freezing reserve plus ~40 B set aside for each call).
    let SIGN_IN_RESERVE : Nat = 100_000_000_000;

    // Unlocks of the last day, for everyone. Each entry cost ~26 B cycles, so
    // the balance bounds the length. Not stable: an upgrade clears it.
    var unlocks : [(Principal, Int)] = [];

    // ── Public methods ─────────────────────────────────────────────────────

    /// Returns the canister's vetKD public key for the vault derivation path.
    /// Used by clients to verify decrypted master keys. Free + uncached
    /// (cheap to recompute, but clients should cache for the session).
    public func vault_public_key() : async Blob {
        let { public_key } = await ic.vetkd_public_key({
            canister_id = null;
            context = VAULT_CONTEXT;
            key_id = { curve = #bls12_381_g2; name = KEY_NAME };
        });
        public_key
    };

    /// Returns the caller's vault master key, encrypted under their transport
    /// public key. Caller MUST be authenticated (no anonymous principals).
    /// Cycle cost is paid by this canister out of its own balance.
    public shared(msg) func vault_encrypted_key(transport_public_key : Blob) : async Blob {
        let caller = msg.caller;
        if (Principal.isAnonymous(caller)) {
            throw Error.reject("anonymous principals cannot derive vault keys");
        };
        if (transport_public_key.size() == 0) {
            throw Error.reject("transport_public_key is required");
        };
        let now : Int = Time.now();
        unlocks := Array.filter<(Principal, Int)>(unlocks, func((_, at)) { now - at < DAY_NS });
        // Oldest first, so the first of the caller's entries is the next to expire.
        let mine = Array.filter<(Principal, Int)>(unlocks, func((p, _)) { p == caller });
        if (mine.size() >= UNLOCKS_PER_DAY) {
            let minutes = (mine[0].1 + DAY_NS - now) / 60_000_000_000 + 1;
            throw Error.reject(
                "You have opened your vault " # Nat.toText(UNLOCKS_PER_DAY) #
                " times in the last 24 hours, which is the limit. Try again in " #
                waitText(minutes) # ". Your files are safe."
            );
        };
        if (Cycles.balance() < VETKD_CALL_CYCLES + SIGN_IN_RESERVE) {
            throw Error.reject("The vault can't be opened right now. Your files are safe. Please try again later.");
        };
        // Counted before the await, so calls sent together cannot pass the limit.
        unlocks := Array.append(unlocks, [(caller, now)]);
        Cycles.add<system>(VETKD_CALL_CYCLES);
        try {
            let { encrypted_key } = await ic.vetkd_derive_key({
                input = Principal.toBlob(caller);
                context = VAULT_CONTEXT;
                key_id = { curve = #bls12_381_g2; name = KEY_NAME };
                transport_public_key = transport_public_key;
            });
            encrypted_key
        } catch (e) {
            // No key came back, so it does not use up one of the member's unlocks.
            // Otherwise a vetKD outage would lock members out for a day after it.
            forgetUnlock(caller, now);
            throw e;
        }
    };

    func waitText(minutes : Int) : Text {
        if (minutes == 1) { "1 minute" }
        else if (minutes < 120) { Int.toText(minutes) # " minutes" }
        else { Int.toText((minutes + 59) / 60) # " hours" }
    };

    func forgetUnlock(who : Principal, at : Int) {
        var dropped = false;
        unlocks := Array.filter<(Principal, Int)>(unlocks, func((p, t)) {
            if (not dropped and p == who and t == at) { dropped := true; false } else { true }
        });
    };

    // ── HQ container session tokens ──────────────────────────────────────────
    // The OCI gateway (hq.cafreso.com) gates each user's /u/<slug>/* route with a
    // Caddy forward_auth check. The credential is an HMAC-signed token THIS
    // canister mints for the authenticated caller. II ownership is proven
    // natively — the IC verifies the delegation, so msg.caller is unforgeable —
    // and the principal is bound into a token the gateway verifier re-checks with
    // a shared secret (Python stdlib hmac). Token format:
    //   v1.<principalText>.<expSeconds>.<hmacHex>
    // hmac = HMAC-SHA256(secret, "v1.<principalText>.<expSeconds>").

    // Principals allowed to set/rotate the shared secret. The secret itself is
    // NEVER exposed by any query. Two are permitted:
    //   • the HQ ops principal (revenue/admin II) — can rotate from an admin UI
    //   • the canister deploy controller — lets the secret be bootstrapped from
    //     dfx at deploy time, so it never has to transit a browser.
    let HQ_ADMIN : Principal =
      Principal.fromText("rc62u-qypnw-bbkkp-d56wk-tnzaq-vwhi2-cqqay-q56hw-gsqbp-6wegl-jae");
    let HQ_DEPLOYER : Principal =
      Principal.fromText("tzw3r-vl6w2-4gbq6-4kxdl-cqq35-q2kji-t34ph-pqyhj-4enus-dpe53-sqe");

    func isHqAdmin(p : Principal) : Bool {
      p == HQ_ADMIN or p == HQ_DEPLOYER
    };

    // Session lifetime; the shell re-mints before expiry while the II delegation
    // is still valid.
    let HQ_SESSION_TTL_SECONDS : Int = 1800; // 30 minutes

    // Shared HMAC secret, set by the admin and mirrored into the gateway's
    // HQ_SESSION_SECRET env. Empty until configured → minting is disabled.
    stable var hqSecret : Blob = "";

    // ── CafresoPages order ledger (for plan proofs) ──────────────────────────
    // The IndexCanister holds the on-chain order ledger. We read a paid order
    // via getOrderForMint — a least-privilege accessor the IndexCanister exposes
    // to THIS canister's principal ONLY (the public getOrder is buyer/admin-gated
    // and would return null for us). GlobalOrder.buyer is server-set + unforgeable,
    // and an order only reaches status "paid" after a real ICP transfer (the
    // canister pulls the price via icrc2_transfer_from). See mintPlanToken.
    type MintOrder = {
      buyer : Text;
      status : Text;
      itemsJson : Text;
      timestampUpdated : Int;
    };
    let orderIndex : actor {
      getOrderForMint : (Int) -> async (?MintOrder);
    } = actor ("bek5d-2qaaa-aaaab-agqrq-cai");

    let PLAN_PERIOD_NS : Int = 30 * 24 * 60 * 60 * 1_000_000_000; // 30 days

    func hexVal(c : Char) : ?Nat8 {
      let n = Char.toNat32(c);
      if (n >= 48 and n <= 57) { ?Nat8.fromNat(Nat32.toNat(n - 48)) }        // 0-9
      else if (n >= 97 and n <= 102) { ?Nat8.fromNat(Nat32.toNat(n - 87)) }  // a-f
      else if (n >= 65 and n <= 70) { ?Nat8.fromNat(Nat32.toNat(n - 55)) }   // A-F
      else { null };
    };

    func hexToBytes(t : Text) : ?[Nat8] {
      let buf = Buffer.Buffer<Nat8>(t.size() / 2);
      var hi : ?Nat8 = null;
      for (c in t.chars()) {
        switch (hexVal(c)) {
          case (null) { return null };
          case (?nib) {
            switch (hi) {
              case (null) { hi := ?nib };
              case (?h) { buf.add(h * 16 + nib); hi := null };
            };
          };
        };
      };
      switch (hi) { case (null) { ?Buffer.toArray(buf) }; case (?_) { null } };
    };

    /// Admin-only: set/rotate the HMAC secret shared with the gateway verifier.
    /// `secretHex` is lowercase/upper hex (>= 32 chars / 16 bytes recommended).
    public shared (msg) func setHqSessionSecret(secretHex : Text) : async () {
      if (not isHqAdmin(msg.caller)) {
        throw Error.reject("only the HQ admin may set the session secret");
      };
      switch (hexToBytes(secretHex)) {
        case (null) { throw Error.reject("secret must be valid hex") };
        case (?bytes) {
          if (bytes.size() < 16) {
            throw Error.reject("secret too short (>= 16 bytes / 32 hex chars)");
          };
          hqSecret := Blob.fromArray(bytes);
        };
      };
    };

    /// Whether an HQ session secret has been configured (no secret leaked).
    public query func hqSessionConfigured() : async Bool {
      hqSecret.size() > 0
    };

    /// Mint a short-lived HQ session token for the authenticated caller. The
    /// gateway verifier accepts it for the caller's container only.
    public shared (msg) func mintHqSession() : async { token : Text; exp : Int } {
      let caller = msg.caller;
      if (Principal.isAnonymous(caller)) {
        throw Error.reject("sign in with Internet Identity to mint an HQ session");
      };
      if (hqSecret.size() == 0) {
        throw Error.reject("HQ sessions are not configured yet");
      };
      let nowSec : Int = Time.now() / 1_000_000_000;
      let exp : Int = nowSec + HQ_SESSION_TTL_SECONDS;
      let signed : Text = "v1." # Principal.toText(caller) # "." # Int.toText(exp);
      let tag = Sha256.hmac(Blob.toArray(hqSecret), Blob.toArray(Text.encodeUtf8(signed)));
      { token = signed # "." # Sha256.toHex(tag); exp = exp };
    };

    /// Mint a PLAN proof for the caller, derived from a paid on-chain order.
    /// Verifies (against the unforgeable order ledger) that `orderId` belongs to
    /// the caller, is paid, contains a cafresohq-<plan> item, and is within the
    /// subscription period — then HMAC-signs the plan tier. The fleet applies the
    /// plan only on a valid token, so a user can't self-assign a tier they didn't
    /// pay for. Token: v1plan.<principal>.<plan>.<exp>.<hmacHex>.
    public shared (msg) func mintPlanToken(orderId : Int) : async {
      token : Text;
      plan : Text;
      exp : Int;
    } {
      let caller = msg.caller;
      if (Principal.isAnonymous(caller)) {
        throw Error.reject("sign in with Internet Identity to claim a plan");
      };
      if (hqSecret.size() == 0) {
        throw Error.reject("HQ sessions are not configured yet");
      };
      let found = await orderIndex.getOrderForMint(orderId);
      let order = switch (found) {
        case (null) { throw Error.reject("order not found") };
        case (?o) { o };
      };
      if (order.buyer != Principal.toText(caller)) {
        throw Error.reject("order does not belong to caller");
      };
      if (order.status != "paid") {
        throw Error.reject("order is not paid");
      };
      // Derive the plan tier from the order's items. Match the QUOTE-DELIMITED
      // slug (not a bare substring) so a tier can't be confused by a longer
      // slug that merely contains a tier name (e.g. "cafresohq-pro-promo").
      // Most-specific first; the two canonical slugs don't contain each other.
      let items = order.itemsJson;
      let plan : Text =
        if (Text.contains(items, #text "\"cafresohq-always-on\"")) { "always-on" }
        else if (Text.contains(items, #text "\"cafresohq-pro\"")) { "pro" }
        else if (Text.contains(items, #text "\"cafresohq-free\"")) { "free" }
        else { throw Error.reject("order has no CafresoHQ plan item") };
      // Still within the subscription period?
      if (Time.now() - order.timestampUpdated > PLAN_PERIOD_NS) {
        throw Error.reject("subscription period has elapsed");
      };
      let nowSec : Int = Time.now() / 1_000_000_000;
      let exp : Int = nowSec + 300; // 5 min — used immediately by the shell
      let signed : Text = "v1plan." # Principal.toText(caller) # "." # plan # "." # Int.toText(exp);
      let tag = Sha256.hmac(Blob.toArray(hqSecret), Blob.toArray(Text.encodeUtf8(signed)));
      { token = signed # "." # Sha256.toHex(tag); plan = plan; exp = exp };
    };

    // ── Diagnostics ────────────────────────────────────────────────────────
    public query func cycle_balance() : async Nat {
        Cycles.balance()
    };

    public query func key_config() : async { key_name : Text; context : Blob } {
        { key_name = KEY_NAME; context = VAULT_CONTEXT }
    };
}
