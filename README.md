# My_Research — product supply-chain proof-of-concept

## Project layout

```text
frontend/                 React frontend and packaged ZKP/browser artifacts
backend/
  app/                    Python authentication and Anvil server
  scripts/                Startup, reset, password, and sample utilities
  data/                   Persistent Anvil state and contract metadata
  tests/                  Backend regression tests
  venv313/                Python virtual environment
  requirements.txt        Python dependencies
blockchain/
  contracts/              Solidity contracts
  circuits/               Circom source and generated ZKP artifacts
.tools/foundry/           Local Foundry/Anvil executables
scripts/                  Compatibility launchers
```

This standalone project uses a Python-hosted local EVM and a Solidity
supply-chain contract. It models two supply-chain stakeholders:

- **Manufacturer:** registers a medicine product and offers it to a distributor.
- **Distributor:** accepts the assigned shipment.
- **Contract administrator:** assigns manufacturer/distributor roles to wallet
  addresses. The deploying wallet is the administrator.

## What goes on-chain

The browser constructs a deterministic Poseidon commitment from all six product
fields. The circuit's final hash input is fixed to zero; there is no user-provided
or random salt. Registration submits that commitment and packed 16-bit Bloom
bit positions for the product's unique, normalized character trigrams. The
browser derives three positions per q-gram. Solidity stores the commitment,
role/custody state, registration block, and three Bloom bits in the 2048-bit
exact-match Bloom group. It also inserts q-gram positions into a 32768-bit
leaf Bloom filter keyed by the Ethereum block that mined the registration and
updates the binary Bloom summaries from that leaf to the root.
Packed q-gram positions are emitted as public on-chain event data for
product-level Dice matching. Q-gram hashes and raw product fields are not sent
to or stored on-chain.

Neither commitments nor Bloom bit positions provide strong confidentiality.
Someone can guess likely product values, derive their commitment and Bloom
positions, and compare them with public chain data. This prototype is not
suitable for sensitive product details. The Bloom filter is a probabilistic
index, not encryption: Bloom positives can be false positives and cannot prove
authenticity.

## Verification modes and comparison

The verifier enters the **complete** product details. The browser computes the
same deterministic commitment and looks it up on-chain to obtain its registration
block and Bloom group. No registration transaction hash, salt, or JSON file is
needed.

1. **Bloom-only:** tests the product's assigned group Bloom filter. A
   positive means “possible match,” not proof.
2. **Groth16-only:** generates a Circom witness and proof in the browser, then
   verifies the proof against the on-chain commitment.
3. **Fuzzy q-gram + Dice fallback:** if the exact commitment is absent, the app
   generates normalized character trigrams from all six entered fields,
   derives three bit positions per q-gram, and submits those positions in one
   transaction that screens the complete hierarchical Bloom tree. The contract
   records an audit summary and emits the candidate block numbers. The browser
   retrieves `ProductQgramBitPositions` events from passing leaf blocks and
   ranks products using unique bit-position sets and Dice similarity. The
   transaction receipt gas includes full hierarchy screening, candidate
   collection, and audit-result storage/event costs; browser-side q-gram
   generation, event retrieval, and Dice scoring are excluded. The query's
   packed bit positions are public in transaction calldata, although product
   text remains off-chain. A fuzzy-verification transaction can mine
   registrations waiting in the local batch. The administrator, manufacturer,
   or distributor can set the shared minimum similarity threshold once (initially
   90%); it cannot be changed after its first successful configuration.
   Block-level screening counts query q-grams whose three bit positions are set
   in the block-level Bloom filter; it requires `ceil(Q × threshold / 100)`
   matches, where `Q` is the query's unique q-gram count. For products inside a
   passing block, the temporary tree inspector shows tree/block query-bit
   coverage as `(2 × common bits) / (2 × query bits) × 100` and compares it
   with the configured threshold; this display metric does not change on-chain
   q-gram screening. Product-level Dice remains `2|A∩P| / (|A|+|P|)` over unique Bloom
   bit positions in the query (`A`) and product (`P`). Position collisions are
   accepted and can create approximate false matches. Results identify
   candidate products and show their scores and processing time, but fuzzy
   similarity is not proof that product details are identical.

Product records support these dosage forms: Tablet, Syrup, Capsule, Cream,
Injection, Drops, Gel, Inhaler, Ointment, Other, Powder, Solution, Spray, and
Suspension. Adding the expanded list changes the Groth16 circuit; when the
backend starts with older deployment metadata, it deploys a new verifier and
supply-chain contract. Existing records remain on the old contract and are not
migrated. Product and manufacturer names support up to 62 UTF-8 bytes each.
The browser encodes each name into two zero-padded 31-byte chunks, includes its
byte length in the Poseidon11 commitment, and proves the same encoding in Circom.

The packed per-product q-gram bit positions are emitted in transaction logs;
the additional block-level Bloom bits are stored in contract state. Sending
three 16-bit positions per q-gram instead of a 32-byte q-gram hash reduces
registration calldata and event data. Existing deployments do not contain this
encoding or the current filter and cannot be upgraded; back up, then
intentionally reset/redeploy the local chain and re-register products (for
example from the source CSV). Restarting the local chain resets its in-memory
state.

Every product registration inserts its three Bloom bits into a group-level
2048-bit filter. Groups are assigned by successful registration order, ten
products per group: products 1–10 update group 1 even when registered in
different blockchain blocks; products 11–20 update group 2, and so on.
Registration remains one ordinary transaction per product. The contract stores
both the actual registration block and the Bloom group number.

The exact Bloom filter uses groups of 10 successful registrations; these groups
are not Ethereum block numbers. Each q-gram leaf filter is keyed by the actual
mined block number and stores the union of positions contributed by products in
that block. The contract maintains a dynamically growing binary hierarchy:
each parent is the bitwise union of its two children, and each registration
updates its leaf and ancestors, including later registrations mined in the same
block. Screening first checks the root, then descends
only into passing branches, within bounded read-only calls. Bloom unions can
produce false-positive parent matches when positions come from different
children, but cannot reject a child that would pass the same q-gram threshold.
The result reports hierarchy nodes visited; product events are fetched only
from passing leaves, and Dice scoring is limited to their products.

The hierarchy can reduce fuzzy-screening work when summaries prune branches,
but worst-case screening remains `O(BQ)` and can add registration gas and
storage writes. Parent filters may become dense and pass frequently. Compare
verification gas with registration gas when evaluating the trade-off. The
shared threshold is stored in the contract and can be configured once by an
authorized stakeholder; after the first successful configuration, it cannot
be changed. Legacy command-line registrations without product details remain
exact-match only and do not have bit-position events for fuzzy search.

Registration gas is estimated against Anvil's pending block so the estimate
accounts for creating that block's q-gram leaf and updating its tree ancestors.
If a failed transaction consumes its full gas limit, the application reports
it as out of gas and includes the originating CSV row when available.

The one-time threshold rule is enforced by the deployed contract. The backend
tracks the deployed contract version and deploys a new contract when that
version changes; it does not reset persistent Anvil state. Products registered
in the previous contract are not copied to the new one, so retain the source
dataset and re-import it after a contract-version update.

Verification results show overall elapsed verification time alongside
on-chain computational complexity and EVM gas. Exact Bloom and Groth16 gas
are measured by tracing their read-only calls with Anvil's `debug_traceCall`;
they do not create transactions or charge fees. Fuzzy gas is the actual
`gasUsed` from the state-changing full-screening transaction receipt, including
recording the result. Q-gram hashing and initial hash-to-position derivation
happen in the browser, so they have no EVM gas.
End-to-end time covers the verification flow, including transaction
confirmation and applicable off-chain work, but excludes the additional
read-only gas-trace requests for Exact Bloom and Groth16. The exact Bloom check
performs three bit checks, giving `O(1)` work. The fixed Groth16 verifier is
reported as `O(1)`.

For fuzzy screening, let `B` be the number of q-gram block leaves and `Q` the
number of query q-grams. A hierarchy node evaluates up to three Bloom
positions per query q-gram. The results report the actual `V` hierarchy nodes
evaluated and label hierarchy traversal as `O(V)`. Each visited node still
checks query q-grams, so the complete screening work depends on both `V` and
`Q`; its worst-case asymptotic complexity remains `O(BQ)` because the hierarchy
may visit all nodes. Product-level Dice scoring is off-chain and excluded from
this on-chain complexity. The results also show the latest completed run for
each verification method, retaining the numerical Dice equation beside each
candidate score.

The shared Dice threshold can be configured once by the administrator,
manufacturer, or distributor; it applies to all users.

## Prerequisites

- Python 3.12+
- Internet access on first run so `py-solc-x` can download Solidity 0.8.24
- Node.js dependencies are not needed to run the packaged frontend.

The local EVM, Solidity compilation/deployment, transaction batch monitor, and
static web server run in Python. No Node.js, npm, Vite, or Hardhat process is
used to run the application. Python serves the packaged browser frontend and
proving artifacts directly; JavaScript still runs in the browser as part of
that frontend.

The Groth16 verifier and proving key are for local research only. This generated
key is **not suitable for production**. A real deployment requires a
documented, independently verifiable trusted setup, reviewed circuit,
production verifier, and security audit.

The circuit encodes product and manufacturer names as UTF-8 strings of at most
62 bytes each. Price is represented in cents, dates as Unix seconds, and dosage
form as an enum. It constrains dosage form, date ordering, and input ranges.

## Run locally

Configure local application logins in PowerShell from the project directory:

```powershell
py -3.13 -m venv backend\venv313
.\backend\venv313\Scripts\python.exe -m pip install -r backend\requirements.txt
Copy-Item backend\.env.example backend\.env
.\backend\venv313\Scripts\python.exe backend\scripts\hash_password.py
```

Run `backend\scripts\hash_password.py` three times, using a distinct password of at
least 12 characters for each of the `admin`, `manufacturer`, and `distributor`
users. Paste each output hash into that user's `passwordHash` in `.env`, keeping
the configured `accountIndex` values 0, 1, and 2. `.env` is ignored by Git and
must not be shared. The backend verifies passwords with PBKDF2-HMAC-SHA256;
the browser never receives password hashes or private keys.

The account index maps a configured login to a local-chain signer: index 0 is
the contract administrator, index 1 is initialized as Manufacturer, and index
2 is initialized as Distributor whenever contracts are freshly deployed. The
administrator can still change roles from the admin panel. On normal restarts,
existing role assignments persist from Anvil state. The Solidity role checks
and `msg.sender` attribution are unchanged.

The application uses persistent Foundry Anvil accounts and state. It derives ten
stable development accounts from the fixed Anvil development mnemonic. It never
logs or sends private keys to the browser. The login session uses an HttpOnly,
SameSite cookie and expires after eight hours. Anvil blockchain state persists
in `backend/data/anvil-state.json`, while deployment addresses persist in
`backend/data/pharmachain-deployment.json`. The local Python app binds to loopback and
is for research only, not production or real funds.

Before submitting a transaction, the local backend checks that the authenticated
account can cover its maximum gas fee. If its persistent Anvil balance is too low,
the backend replenishes that development account without resetting chain state or
removing registered products.

In another PowerShell terminal, run:

```powershell
.\backend\venv313\Scripts\python.exe backend\scripts\start_local_chain.py
```

The Python process compiles and deploys the contracts, starts the local EVM
JSON-RPC endpoint and batch monitor, and serves the static frontend. Keep it
running and open `http://127.0.0.1:5173`. Sign in with the configured local
application username and password. The Python backend signs each allowlisted
contract transaction with the private key for the authenticated account index;
the contract continues to authorize the corresponding stakeholder address.

Normal Python restarts reconnect to the existing Anvil chain and contract
addresses. Stopping and restarting Anvil with the saved state also preserves
state. Reset is separate and must be invoked intentionally.

If startup reports that Anvil could not parse `backend/data/anvil-state.json`,
the saved snapshot is invalid or truncated. The application preserves it and
reports Anvil's diagnostic; restore a known-good backup or intentionally reset
the development chain. Resetting replaces the active chain state.

To reset the development chain safely:

```powershell
.\backend\scripts\reset_anvil.ps1 -ConfirmReset YES
```

The reset script creates a timestamped backup by default, stops the app and
Anvil listeners, deletes `backend/data/anvil-state.json` and
`backend/data/pharmachain-deployment.json`, starts a fresh Anvil chain with the same
chain ID and account addresses, and requires `-ConfirmReset YES`. Use
`-SkipBackup` only if you knowingly accept losing the backup option. Use
`-StartApp` to start the Python application immediately after reset.

The manufacturer dashboard defaults to a minimum of **10 separate product
registration transactions per block**. Select 2, 5, 10, 20, or 50 and apply the
setting to experiment. Each product submission is an independent transaction
signed by the local backend; the local monitor mines as soon as the pending
count reaches the selected minimum. Registrations below the threshold remain
pending until more arrive—there is no time-based mining trigger. The dashboard
lists pending registrations and confirms the mined block, receipt-backed
transaction hashes, and block number. Other supported supply-chain actions are
mined when there are no valid pending product registrations, so they do not
flush a partial registration batch.

### Add command-line sample registrations

With the Python app running, open a second PowerShell window in the project
directory and run:

```powershell
.\backend\venv313\Scripts\python.exe backend\scripts\add_sample_data.py --count 10 --batch-size 10
```

The script prompts for the configured administrator and manufacturer
usernames and passwords, sets the chosen batch threshold, and submits each
sample through the authenticated backend signer. Before running it, sign in
to the application as admin and assign the Manufacturer role to the configured
manufacturer account. No private keys are required or exposed. Sample
commitments are opaque demo values, not hashes of product form fields, so they
appear in the ledger but cannot be used for form-based Groth16 product
verification.

### Register products from CSV in the browser

The Manufacturer dashboard also has **Register products from CSV**. Download
the example CSV from that panel or use these columns (the importer accepts
either the field names or the human-readable headings shown here):

```csv
productName,manufacturerName,dosageForm,manufacturingDate,expiryDate,price
Example Product,Example Pharma,Tablet,2025-01-15,2030-01-15,4.99
```

For example, `Product name,Manufacturer name,Dosage form,Manufacturing date,Expiry date,Price (LKR)` is also accepted.
Dates use `YYYY-MM-DD`; dosage form must be Tablet, Syrup, Capsule, Cream, or
Injection. The browser computes the same commitment and packed q-gram bit
positions as manual form entry. It checks the on-chain commitment list once per
import, then submits each product separately through the authenticated backend signer;
the contract also rejects duplicate commitments. Accepted transactions join the
configured block batch. Raw product fields and q-gram hashes stay in the
browser; the commitment and derived Bloom positions are sent on-chain. Each
import supports up to 200,000 product rows and CSV files smaller than 100 MB.

## Tests

```powershell
.\backend\venv313\Scripts\python.exe -m unittest discover -s backend/tests
```

The tests cover supported batch sizes, registration filtering, packed q-gram
bit-position event registration, stakeholder-controlled shared Dice
threshold, and independent transactions waiting for and confirming in one
block. Fuzzy verification tests confirm full screening, persistent audit
summaries, candidate-block events, receipt gas reporting, and mining when a
verification arrives during a partial registration batch. A 50-registration
q-gram batch was also verified to mine in a single local block. The browser's
Groth16 verification uses the packaged local WASM and proving key.

## Scope and limitations

- No application database is used.
- Product field data are transient browser inputs and are not persisted by the
  app. Re-enter the same fields to recompute the deterministic commitment.
- Commitments are unsalted and deterministic, so this version does not protect
  low-entropy product details against guessing from public chain data.
- The Bloom filter contains commitments (hashed data), never raw product fields.
- Current handoff is one product record from one manufacturer to one assigned
  distributor; quantity splitting, pharmacies, QR labels, and ZKP security
  ceremonies are outside this first milestone.
- This is a local research prototype, not a production medicines registry.
