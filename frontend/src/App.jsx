import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  JsonRpcProvider,
  keccak256,
  solidityPackedKeccak256,
  toBeHex,
  zeroPadValue
} from "ethers";
import {
  CONTRACT_ADDRESS,
  EXPECTED_CHAIN_ID,
  getContract,
  ROLE_NAMES,
  shorten,
  STATUS_NAMES,
  isValidWalletAddress
} from "./contract.js";
import {
  calculateCommitment,
  createDiceSimilarityDetails,
  decodeQgramBitPositions,
  DOSAGE_FORMS,
  encodeQgramBitPositionGroups,
  formatPrice,
  productCircuitInput,
  productQgramBitPositionGroups,
  QGRAM_BLOOM_FILTER_SIZE,
  uniqueBitPositions
} from "./product.js";
import {
  createProductProof,
  solidityProof
} from "./zkp.js";
import { CSV_HEADERS, parseProductsCsv } from "./csv.mjs";

const EMPTY_PRODUCT = {
  productName: "",
  manufacturerName: "",
  dosageForm: DOSAGE_FORMS[0],
  manufacturingDate: "",
  expiryDate: "",
  price: ""
};
const BATCH_SIZES = [2, 5, 10, 20, 50];
const MAX_CSV_ROWS = 200_000;
const MAX_CSV_FILE_SIZE_BYTES = 100_000_000;
const QGRAM_BLOCKS_PER_SCREEN_CALL = 16;
const TEMP_VERIFICATION_GAS_LIMIT = 10_000_000n;
const VERIFICATION_GAS_LIMIT_ERROR = "Gas limit exceeded (10,000,000 gas).";
const COMMITMENT_PAGE_SIZE = 100;
const BLOOM_PROBE_COUNT = 3;
const COMMITMENT_BLOOM_BITS = 2048;

function bytes32(value) {
  return zeroPadValue(toBeHex(value), 32);
}

function minimumBlockQueryOverlap(queryCount, thresholdPercent) {
  return Math.ceil(queryCount * thresholdPercent / 100);
}

function bloomBitIndex(hash, filterSize) {
  return Number(BigInt(hash) % BigInt(filterSize));
}

function commitmentBloomBitPositions(commitment) {
  return [
    bloomBitIndex(keccak256(commitment), COMMITMENT_BLOOM_BITS),
    ...[1, 2].map((seed) =>
      bloomBitIndex(
        solidityPackedKeccak256(["bytes32", "uint8"], [commitment, seed]),
        COMMITMENT_BLOOM_BITS
      )
    )
  ];
}

function contiguousBlockRanges(blockNumbers) {
  if (blockNumbers.length === 0) return [];

  const ranges = [];
  let rangeStart = blockNumbers[0];
  let rangeEnd = rangeStart;
  for (const blockNumber of blockNumbers.slice(1)) {
    if (blockNumber === rangeEnd + 1) {
      rangeEnd = blockNumber;
      continue;
    }
    ranges.push([rangeStart, rangeEnd]);
    rangeStart = blockNumber;
    rangeEnd = blockNumber;
  }
  ranges.push([rangeStart, rangeEnd]);
  return ranges;
}

async function traceContractCallGas(provider, contract, from, functionName, args) {
  const transaction = {
    to: contract.target,
    from,
    data: contract.interface.encodeFunctionData(functionName, args),
    gas: toBeHex(TEMP_VERIFICATION_GAS_LIMIT)
  };
  const trace = await provider.send("debug_traceCall", [
    transaction,
    "latest",
    {
      disableMemory: true,
      disableStorage: true,
      disableStack: true
    }
  ]);
  if (trace?.failed) {
    throw new Error(trace.error || `The EVM trace for ${functionName} failed.`);
  }
  if (trace?.gas === undefined) {
    throw new Error(`The EVM trace for ${functionName} did not include gas data.`);
  }
  return { gas: BigInt(trace.gas) };
}

async function tryTraceContractCallGas(provider, contract, from, functionName, args) {
  try {
    return await traceContractCallGas(provider, contract, from, functionName, args);
  } catch (error) {
    return {
      gas: null,
      error: errorMessage(error)
    };
  }
}

function errorMessage(error) {
  return error?.shortMessage || error?.reason || error?.message || "Unexpected error";
}

function isGasLimitExceededError(error) {
  const messages = [
    error?.message,
    error?.shortMessage,
    error?.info?.error?.message,
    error?.error?.message,
    error?.cause?.message
  ].filter((message) => typeof message === "string");
  return messages.some((message) =>
    /out[\s_-]*of[\s_-]*gas|gas limit|gas required exceeds|exceeds (the )?(gas|allowance)|intrinsic gas too low|ran out of gas/i.test(message)
  );
}

function verificationErrorMessage(error) {
  if (isGasLimitExceededError(error)) {
    return VERIFICATION_GAS_LIMIT_ERROR;
  }
  return errorMessage(error);
}

function logVerificationError(method, stage, error) {
  const rpcError = error?.info?.error || error?.error || error?.cause;
  const displayMessage = verificationErrorMessage(error);
  const gasLimitExceeded = displayMessage === VERIFICATION_GAS_LIMIT_ERROR;
  console.error("[PharmaChain] Verification failed", {
    method,
    stage,
    code: error?.code,
    shortMessage: gasLimitExceeded ? displayMessage : error?.shortMessage,
    reason: error?.reason,
    message: displayMessage,
    originalMessage: error?.message,
    rpcCode: rpcError?.code,
    rpcMessage: rpcError?.message,
    revertData: typeof error?.data === "string"
      ? error.data
      : typeof rpcError?.data === "string"
        ? rpcError.data
        : undefined,
    stack: error?.stack
  });
}

async function postJson(path, payload) {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload)
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "The application request failed.");
  return result;
}

function formatTransaction(hash) {
  return hash ? `${hash.slice(0, 14)}...${hash.slice(-8)}` : "—";
}

function validateCsvProduct(product, rowNumber) {
  for (const field of ["manufacturingDate", "expiryDate"]) {
    const value = product[field];
    const date = /^\d{4}-\d{2}-\d{2}$/.test(value)
      ? new Date(`${value}T00:00:00.000Z`)
      : null;
    if (!date || !Number.isFinite(date.getTime()) || date.toISOString().slice(0, 10) !== value) {
      throw new Error(`CSV row ${rowNumber}: ${field} must be a valid YYYY-MM-DD date.`);
    }
  }
  if (!DOSAGE_FORMS.includes(product.dosageForm)) {
    throw new Error(`CSV row ${rowNumber}: dosageForm must be ${DOSAGE_FORMS.join(", ")}.`);
  }
  try {
    productCircuitInput(product);
  } catch (error) {
    throw new Error(`CSV row ${rowNumber}: ${errorMessage(error)}`);
  }
}

function ProductFields({ value, onChange, includePrice = true }) {
  const update = (field) => (event) =>
    onChange((previous) => ({ ...previous, [field]: event.target.value }));

  return (
    <div className="form-grid">
      <label>
        Product name <small>1–62 UTF-8 bytes</small>
        <input
          required
          maxLength={62}
          value={value.productName}
          onChange={update("productName")}
          placeholder="e.g. Paracetamol"
        />
      </label>
      <label>
        Manufacturer name <small>1–62 UTF-8 bytes</small>
        <input
          required
          maxLength={62}
          value={value.manufacturerName}
          onChange={update("manufacturerName")}
          placeholder="e.g. Northstar Labs"
        />
      </label>
      <label>
        Dosage form
        <select value={value.dosageForm} onChange={update("dosageForm")}>
          {DOSAGE_FORMS.map((form) => (
            <option key={form}>{form}</option>
          ))}
        </select>
      </label>
      <label>
        Manufacturing date
        <input
          required
          type="date"
          value={value.manufacturingDate}
          onChange={update("manufacturingDate")}
        />
      </label>
      <label>
        Expiry date
        <input
          required
          type="date"
          value={value.expiryDate}
          onChange={update("expiryDate")}
        />
      </label>
      {includePrice && (
        <label>
          Price
          <input
            required
            inputMode="decimal"
            value={value.price}
            onChange={update("price")}
            placeholder="e.g. 12.50"
          />
        </label>
      )}
    </div>
  );
}

function Modal({ title, onClose, children }) {
  useEffect(() => {
    const handleKeyDown = (event) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [onClose]);

  return (
    <div
      className="modal-backdrop"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <section
        className="modal-panel"
        role="dialog"
        aria-modal="true"
        aria-labelledby="modal-title"
      >
        <div className="section-title modal-title">
          <h2 id="modal-title">{title}</h2>
          <button className="modal-close" type="button" onClick={onClose} aria-label="Close dialog">
            ×
          </button>
        </div>
        {children}
      </section>
    </div>
  );
}

function App() {
  const provider = useMemo(
    () => new JsonRpcProvider("http://127.0.0.1:8546"),
    []
  );
  const [account, setAccount] = useState("");
  const [role, setRole] = useState(0);
  const [administrator, setAdministrator] = useState("");
  const [chainId, setChainId] = useState(null);
  const [authLoading, setAuthLoading] = useState(true);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [configuredUsers, setConfiguredUsers] = useState([]);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [activeModal, setActiveModal] = useState("");
  const [product, setProduct] = useState(EMPTY_PRODUCT);
  const [csvFile, setCsvFile] = useState(null);
  const [recipient, setRecipient] = useState("");
  const [products, setProducts] = useState([]);
  const [ledgerPage, setLedgerPage] = useState(0);
  const [ledgerPageTotal, setLedgerPageTotal] = useState(0);
  const [ledgerProducts, setLedgerProducts] = useState([]);
  const [ledgerBloomDetails, setLedgerBloomDetails] = useState({});
  const [expandedLedgerBloomCommitment, setExpandedLedgerBloomCommitment] = useState("");
  const [csvFailures, setCsvFailures] = useState([]);
  const [verifyProduct, setVerifyProduct] = useState(EMPTY_PRODUCT);
  const [verification, setVerification] = useState(null);
  const [comparisonResults, setComparisonResults] = useState({});
  const [adminAddress, setAdminAddress] = useState("");
  const [adminRole, setAdminRole] = useState("1");
  const [fuzzyThreshold, setFuzzyThreshold] = useState(90);
  const [fuzzyThresholdConfigured, setFuzzyThresholdConfigured] = useState(false);
  const [selectedFuzzyThreshold, setSelectedFuzzyThreshold] = useState("90");
  const [batchStatus, setBatchStatus] = useState({
    minimumTransactions: 10,
    allowedBatchSizes: BATCH_SIZES,
    pendingRegistrations: [],
    pendingCount: 0,
    remainingTransactions: 10,
    lastBlock: null,
    error: ""
  });
  const [selectedBatchSize, setSelectedBatchSize] = useState("10");
  const [batchError, setBatchError] = useState("");
  const [batchUpdating, setBatchUpdating] = useState(false);
  const registrationSubmittingRef = useRef(false);
  const csvInputRef = useRef(null);

  function recordVerification(result) {
    setVerification(result);
    const mode = result.method.includes("fuzzy q-gram")
      ? "fuzzy"
      : result.method === "Groth16-only"
        ? "groth16"
        : "bloom";
    setComparisonResults((previous) => ({ ...previous, [mode]: result }));
  }

  const contract = useMemo(() => {
    try {
      return getContract(provider);
    } catch {
      return null;
    }
  }, [provider]);

  const loadProducts = useCallback(async (activeContract = contract) => {
    if (!activeContract) return;
    const commitments = await activeContract.getProductCommitments();
    const records = await Promise.all(
      commitments.map(async (commitment) => {
        const record = await activeContract.getProduct(commitment);
        return {
          commitment,
          manufacturer: record.manufacturer,
          currentOwner: record.currentOwner,
          pendingDistributor: record.pendingDistributor,
          createdBlock: Number(record.createdBlock),
          bloomGroup: Number(record.bloomGroup),
          status: Number(record.status),
          exists: record.exists
        };
      })
    );
    setProducts(records.filter((record) => record.exists).reverse());
  }, [contract]);

  const loadLedgerPage = useCallback(async (
    page = ledgerPage,
    activeContract = contract
  ) => {
    if (!activeContract) return;
    const offset = page * COMMITMENT_PAGE_SIZE;
    let commitments;
    let total;
    try {
      const pageResult = await activeContract.getProductCommitmentsPage(
        offset,
        COMMITMENT_PAGE_SIZE
      );
      commitments = Array.from(pageResult[0]);
      total = Number(pageResult[1]);
    } catch (caught) {
      if (!/could not detect|decode|missing|unknown/i.test(errorMessage(caught))) throw caught;
      const allCommitments = await activeContract.getProductCommitments();
      total = allCommitments.length;
      commitments = allCommitments.slice(offset, offset + COMMITMENT_PAGE_SIZE);
    }
    const records = await Promise.all(
      commitments.map(async (commitment) => {
        const record = await activeContract.getProduct(commitment);
        return {
          commitment,
          manufacturer: record.manufacturer,
          currentOwner: record.currentOwner,
          pendingDistributor: record.pendingDistributor,
          createdBlock: Number(record.createdBlock),
          bloomGroup: Number(record.bloomGroup),
          status: Number(record.status),
          exists: record.exists
        };
      })
    );
    setLedgerPage(page);
    setLedgerPageTotal(total);
    setLedgerProducts(records.filter((record) => record.exists).reverse());
  }, [contract, ledgerPage]);

  async function toggleLedgerBloomDetails(item) {
    const key = item.commitment.toLowerCase();
    if (expandedLedgerBloomCommitment === key) {
      setExpandedLedgerBloomCommitment("");
      return;
    }

    setExpandedLedgerBloomCommitment(key);
    if (ledgerBloomDetails[key] && !ledgerBloomDetails[key].error) return;

    const commitmentBitPositions = commitmentBloomBitPositions(item.commitment);
    setLedgerBloomDetails((previous) => ({
      ...previous,
      [key]: { loading: true, commitmentBitPositions }
    }));
    try {
      const logs = await contract.queryFilter(
        contract.filters.ProductQgramBitPositions(item.commitment),
        item.createdBlock,
        item.createdBlock
      );
      if (logs.length > 1) {
        throw new Error(`Expected one q-gram event for this product, found ${logs.length}.`);
      }

      const log = logs[0];
      const allQgramBitPositions = log
        ? decodeQgramBitPositions(log.args.bitPositions)
        : [];
      const bitPositions = uniqueBitPositions(allQgramBitPositions);
      setLedgerBloomDetails((previous) => ({
        ...previous,
        [key]: {
          loading: false,
          commitmentBitPositions,
          bitPositions,
          qgramCount: allQgramBitPositions.length / BLOOM_PROBE_COUNT,
          transactionHash: log?.transactionHash || ""
        }
      }));
    } catch (caught) {
      setLedgerBloomDetails((previous) => ({
        ...previous,
        [key]: {
          loading: false,
          commitmentBitPositions,
          error: errorMessage(caught)
        }
      }));
    }
  }

  const applySession = useCallback(async (profile) => {
    setUsername(profile.username);
    setAccount(profile.address);
    setRole(profile.role);
    setAdministrator(profile.administrator);
    setChainId(BigInt(profile.chainId));
    if (contract) {
      const activeFuzzyThreshold = await contract.fuzzyThresholdPercent();
      setFuzzyThreshold(Number(activeFuzzyThreshold));
      setSelectedFuzzyThreshold(String(activeFuzzyThreshold));
      setFuzzyThresholdConfigured(await contract.fuzzyThresholdConfigured());
      await loadProducts(contract);
    }
  }, [contract, loadProducts]);

  useEffect(() => {
    let active = true;
    const restoreSession = async () => {
      try {
        const response = await fetch("/api/auth/session");
        if (response.status === 401) return;
        const profile = await response.json();
        if (!response.ok) throw new Error(profile.error || "Could not restore login.");
        if (active) await applySession(profile);
      } catch (caught) {
        if (active) setError(errorMessage(caught));
      } finally {
        if (active) setAuthLoading(false);
      }
    };
    void restoreSession();
    return () => {
      active = false;
    };
  }, [applySession]);

  useEffect(() => {
    if (!account || !administrator || account.toLowerCase() !== administrator.toLowerCase()) {
      setConfiguredUsers([]);
      return;
    }
    let active = true;
    fetch("/api/admin/users")
      .then(async (response) => {
        const result = await response.json();
        if (!response.ok) throw new Error(result.error || "Could not read configured users.");
        if (active) setConfiguredUsers(result.users);
      })
      .catch((caught) => {
        if (active) setError(errorMessage(caught));
      });
    return () => {
      active = false;
    };
  }, [account, administrator]);

  const refreshBatchStatus = useCallback(async () => {
    const response = await fetch("/api/batching");
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "Could not read the batch-miner status.");
    setBatchStatus(result);
    setBatchError(result.error || "");
    return result;
  }, []);

  useEffect(() => {
    setSelectedBatchSize(String(batchStatus.minimumTransactions));
  }, [batchStatus.minimumTransactions]);

  useEffect(() => {
    let active = true;
    let timer;
    const refresh = async () => {
      try {
        await refreshBatchStatus();
      } catch (caught) {
        if (active) setBatchError(errorMessage(caught));
      } finally {
        if (active) timer = setTimeout(refresh, 500);
      }
    };
    void refresh();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [refreshBatchStatus]);

  useEffect(() => {
    if (!contract || !batchStatus.lastBlock?.hash) return;
    loadProducts().catch((caught) => setError(errorMessage(caught)));
  }, [batchStatus.lastBlock?.hash, contract, loadProducts]);

  async function signIn(event) {
    event.preventDefault();
    setError("");
    setNotice("");
    setBusy(true);
    try {
      const profile = await postJson("/api/auth/login", { username, password });
      setPassword("");
      await applySession(profile);
      setNotice(`Signed in as ${profile.username}.`);
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setBusy(false);
    }
  }

  async function signOut() {
    setError("");
    try {
      await postJson("/api/auth/logout", {});
      setAccount("");
      setUsername("");
      setRole(0);
      setAdministrator("");
      setProducts([]);
      setNotice("Signed out.");
    } catch (caught) {
      setError(errorMessage(caught));
    }
  }

  async function runAction(operation, arguments_, successMessage) {
    if (!account) {
      setError("Sign in before submitting a transaction.");
      return null;
    }
    if (chainId !== EXPECTED_CHAIN_ID) {
      setError("The application is connected to the wrong blockchain network.");
      return null;
    }
    setError("");
    setNotice("");
    setBusy(true);
    try {
      const result = await postJson("/api/transactions", {
        operation,
        arguments: arguments_
      });
      if (result.pending) {
        setNotice("Transaction submitted and waiting in the local registration batch.");
      } else {
        setNotice(successMessage);
        if (operation !== "setFuzzyThresholdPercent") {
          if (contract) await loadProducts(contract);
          const response = await fetch("/api/auth/session");
          if (response.ok) await applySession(await response.json());
        }
      }
      return result;
    } catch (caught) {
      setError(errorMessage(caught));
      return null;
    } finally {
      setBusy(false);
    }
  }

  async function assignRole(event) {
    event.preventDefault();
    if (!isValidWalletAddress(adminAddress)) {
      setError("Enter a valid Ethereum wallet address.");
      return;
    }
    const result = await runAction(
      "setStakeholderRole",
      { stakeholder: adminAddress, role: Number(adminRole) },
      "Stakeholder role updated."
    );
    if (result) {
      setAdminAddress("");
      const response = await fetch("/api/admin/users");
      if (response.ok) setConfiguredUsers((await response.json()).users);
    }
  }

  async function applyFuzzyThreshold(event) {
    event.preventDefault();
    const threshold = Number(selectedFuzzyThreshold);
    if (!Number.isInteger(threshold) || threshold < 1 || threshold > 100) {
      setError("Dice threshold must be a whole percentage from 1 to 100.");
      return;
    }
    const result = await runAction(
      "setFuzzyThresholdPercent",
      { threshold },
      `Fuzzy Dice threshold set to ${threshold}%.`
    );
    if (result && !result.pending) {
      setFuzzyThreshold(threshold);
      setSelectedFuzzyThreshold(String(threshold));
      setFuzzyThresholdConfigured(true);
    }
  }

  async function applyBatchSize(event) {
    event.preventDefault();
    setBatchUpdating(true);
    setError("");
    setNotice("");
    try {
      const response = await fetch("/api/batching", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ minimumTransactions: Number(selectedBatchSize) })
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || "Could not update the batch size.");
      await refreshBatchStatus();
      setNotice(`Minimum transactions per block set to ${result.minimumTransactions}.`);
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setBatchUpdating(false);
    }
  }

  async function registerProduct(event) {
    event.preventDefault();
    if (registrationSubmittingRef.current) return;
    registrationSubmittingRef.current = true;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      if (!contract || !account || chainId !== EXPECTED_CHAIN_ID) {
        throw new Error("Sign in to the local PharmaChain application before registering a product.");
      }
      const status = await refreshBatchStatus();
      if (status.error) throw new Error(status.error);
      const circuitInput = productCircuitInput(product);
      const commitment = await calculateCommitment(circuitInput);
      const digest = bytes32(commitment);
      const qgramBitPositions = encodeQgramBitPositionGroups(
        productQgramBitPositionGroups(product)
      );
      const result = await postJson("/api/transactions", {
        operation: "registerProduct",
        arguments: { commitment: digest, qgramBitPositions }
      });
      setNotice(
        result.pending
          ? "Product registration submitted. It will remain pending until the batch threshold is reached."
          : "Product registration confirmed in the local chain."
      );
      if (!result.pending) await loadProducts(contract);
      setProduct(EMPTY_PRODUCT);
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      registrationSubmittingRef.current = false;
      setBusy(false);
    }
  }

  async function registerProductsCsv(event) {
    event.preventDefault();
    if (registrationSubmittingRef.current) return;
    registrationSubmittingRef.current = true;
    setBusy(true);
    setError("");
    setNotice("");
    setCsvFailures([]);
    let submittedCount = 0;
    try {
      if (!csvFile) throw new Error("Choose a CSV file first.");
      if (!contract || !account || chainId !== EXPECTED_CHAIN_ID) {
        throw new Error("Sign in to the local PharmaChain application before importing products.");
      }
      if (role !== 1) throw new Error("The connected wallet needs the Manufacturer role.");
      if (csvFile.size > MAX_CSV_FILE_SIZE_BYTES) {
        throw new Error("CSV file must be smaller than 100 MB.");
      }

      const contents = await csvFile.text();
      const rows = parseProductsCsv(contents);
      if (rows.length > MAX_CSV_ROWS) {
        throw new Error(`CSV is limited to ${MAX_CSV_ROWS.toLocaleString("en-US")} product rows per import.`);
      }
      const status = await refreshBatchStatus();
      if (status.error) throw new Error(status.error);
      const pendingCommitments = new Set(
        status.pendingRegistrations.map((item) => item.commitment.toLowerCase())
      );
      const registeredCommitments = new Set();
      try {
        const registeredCount = Number(await contract.getProductCommitmentCount());
        for (
          let offset = 0;
          offset < registeredCount;
          offset += COMMITMENT_PAGE_SIZE
        ) {
          const [commitments] = await contract.getProductCommitmentsPage(
            offset,
            COMMITMENT_PAGE_SIZE
          );
          for (const commitment of commitments) {
            registeredCommitments.add(commitment.toLowerCase());
          }
        }
      } catch (caught) {
        if (!/could not detect|decode|missing|unknown/i.test(errorMessage(caught))) throw caught;
        const commitments = await contract.getProductCommitments();
        for (const commitment of commitments) {
          registeredCommitments.add(commitment.toLowerCase());
        }
      }
      const prepared = [];
      const fileCommitments = new Map();
      const failures = [];
      for (const { rowNumber, product: csvProduct } of rows) {
        try {
          validateCsvProduct(csvProduct, rowNumber);
          const circuitInput = productCircuitInput(csvProduct);
          const commitment = await calculateCommitment(circuitInput);
          const digest = bytes32(commitment);
          const qgramBitPositions = encodeQgramBitPositionGroups(
            productQgramBitPositionGroups(csvProduct)
          );
          const key = digest.toLowerCase();
          if (fileCommitments.has(key)) {
            failures.push({
              rowNumber,
              commitment: digest,
              reason: `Duplicate commitment; matches CSV row ${fileCommitments.get(key)}.`,
              product: csvProduct
            });
            continue;
          }
          if (pendingCommitments.has(key)) {
            failures.push({
              rowNumber,
              commitment: digest,
              reason: "Commitment is already pending registration.",
              product: csvProduct
            });
            continue;
          }
          if (registeredCommitments.has(key)) {
            failures.push({
              rowNumber,
              commitment: digest,
              reason: "Commitment is already registered.",
              product: csvProduct
            });
            continue;
          }
          fileCommitments.set(key, rowNumber);
          prepared.push({ digest, qgramBitPositions, rowNumber, product: csvProduct });
        } catch (caught) {
          failures.push({
            rowNumber,
            commitment: "",
            reason: errorMessage(caught),
            product: csvProduct
          });
        }
      }

      for (const item of prepared) {
        try {
          const result = await postJson("/api/transactions", {
            operation: "registerProduct",
            arguments: {
              commitment: item.digest,
              qgramBitPositions: item.qgramBitPositions,
              csvRowNumber: item.rowNumber
            }
          });
          submittedCount += 1;
          setNotice(
            result.pending
              ? `Submitted ${submittedCount} of ${prepared.length} CSV registration transactions. They remain pending until the batch threshold is reached.`
              : `Submitted ${submittedCount} of ${prepared.length} CSV registration transactions. The batch was confirmed in the local chain.`
          );
        } catch (caught) {
          const reason = errorMessage(caught);
          failures.push({
            rowNumber: item.rowNumber,
            commitment: item.digest,
            reason,
            product: item.product
          });
          setError(
            `CSV row ${item.rowNumber} failed: ${reason}. The import is continuing; failed-record details will be listed when it finishes.`
          );
        }
      }
      setCsvFailures(failures);
      if (failures.length) {
        setError(
          `${failures.length} CSV record(s) failed. Submitted ${submittedCount} of ${prepared.length} valid records. Review the failed-record details below.`
        );
      }
      setCsvFile(null);
      if (csvInputRef.current) csvInputRef.current.value = "";
      await refreshBatchStatus();
      if (failures.length === 0) {
        setNotice(`Submitted ${submittedCount} separate product-registration transactions from CSV. They will be mined when the batch threshold is reached.`);
      }
    } catch (caught) {
      const message = errorMessage(caught);
      setError(
        submittedCount
          ? `Submitted ${submittedCount} CSV registration(s) before stopping. ${message}`
          : message
      );
    } finally {
      registrationSubmittingRef.current = false;
      setBusy(false);
    }
  }

  async function transferProduct(event, item) {
    event.preventDefault();
    if (!isValidWalletAddress(recipient)) {
      setError("Enter a valid distributor wallet address.");
      return;
    }
    const result = await runAction(
      "transferToDistributor",
      { commitment: item.commitment, distributor: recipient },
      "Shipment initiated. The selected distributor must accept it."
    );
    if (result) setRecipient("");
  }

  async function acceptShipment(item) {
    await runAction(
      "acceptShipment",
      { commitment: item.commitment },
      "Shipment accepted. The distributor is now recorded as the owner."
    );
  }

  async function verifyWithBloom() {
    setVerification(null);
    setError("");
    setBusy(true);
    const started = performance.now();
    let stage = "Preparing verification input";
    try {
      const input = productCircuitInput(verifyProduct);
      const commitment = await calculateCommitment(input);
      const digest = bytes32(commitment);
      stage = "Reading product commitment";
      const record = await contract.getProduct(digest);
      if (!record.exists) {
        await runFuzzyMatching(
          verifyProduct,
          "Bloom-only",
          (nextStage) => { stage = nextStage; },
          started
        );
        return;
      }
      const blockNumber = Number(record.createdBlock);
      const bloomGroup = Number(record.bloomGroup);
      stage = "Calling mightContain";
      const result = await contract.mightContain.staticCall(
        bloomGroup,
        digest,
        { gasLimit: TEMP_VERIFICATION_GAS_LIMIT }
      );
      const elapsedMs = (performance.now() - started).toFixed(2);
      stage = "Tracing mightContain execution";
      const trace = await tryTraceContractCallGas(
        provider,
        contract,
        account,
        "mightContain",
        [bloomGroup, digest]
      );
      recordVerification({
        method: "Bloom-only",
        valid: result,
        elapsedMs,
        verificationGas: trace.gas?.toString() ?? null,
        traceError: trace.error,
        note: result
          ? `Possible Bloom match in group ${bloomGroup} only. This is not exact verification and can be a false positive.`
          : `No match in Bloom filter group ${bloomGroup}.`,
        blockNumber,
        bloomGroup
      });
    } catch (caught) {
      logVerificationError("Bloom-only", stage, caught);
      setError(verificationErrorMessage(caught));
    } finally {
      setBusy(false);
    }
  }

  async function runFuzzyMatching(
    product,
    source = "Bloom-only",
    setStage = () => {},
    started
  ) {
    const queryQgramBitPositionGroups = productQgramBitPositionGroups(product);
    const queryQgramCount = queryQgramBitPositionGroups.length;
    if (queryQgramCount === 0) {
      throw new Error("The entered product details do not produce any character trigrams.");
    }
    const queryBitPositions = uniqueBitPositions(
      queryQgramBitPositionGroups.flat()
    );
    const packedQueryBitPositions = encodeQgramBitPositionGroups(
      queryQgramBitPositionGroups
    );
    setStage("Reading fuzzy match threshold");
    const activeThreshold = Number(await contract.fuzzyThresholdPercent());
    setFuzzyThreshold(activeThreshold);
    setSelectedFuzzyThreshold(String(activeThreshold));
    setStage("Screening q-gram Bloom blocks");
    const minimumOverlap = minimumBlockQueryOverlap(queryQgramCount, activeThreshold);
    const candidateBlocks = [];
    const screeningCalls = [];
    let totalNodesVisited = 0;
    let totalBlockCount = 0;
    for (
      let firstBlockIndex = 0;
      firstBlockIndex === 0 || firstBlockIndex < totalBlockCount;
      firstBlockIndex += QGRAM_BLOCKS_PER_SCREEN_CALL
    ) {
      const screeningArgs = [
        packedQueryBitPositions,
        minimumOverlap,
        firstBlockIndex,
        QGRAM_BLOCKS_PER_SCREEN_CALL
      ];
      const screening = await contract.getQgramCandidateBlocks.staticCall(
        ...screeningArgs,
        { gasLimit: TEMP_VERIFICATION_GAS_LIMIT }
      );
      screeningCalls.push(screeningArgs);
      totalBlockCount = Number(screening.totalBlocks);
      totalNodesVisited += Number(screening.nodesVisited);
      candidateBlocks.push(
        ...Array.from(screening.candidateBlocks, (blockNumber) => Number(blockNumber))
      );
    }
    const candidateReductionPercent = totalBlockCount > 0
      ? ((totalBlockCount - candidateBlocks.length) / totalBlockCount) * 100
      : null;

    setStage("Reading product bit positions from candidate blocks");
    const eventFilter = contract.filters.ProductQgramBitPositions(null, null, null);
    const events = [];
    for (const [fromBlock, toBlock] of contiguousBlockRanges(candidateBlocks)) {
      events.push(
        ...await contract.queryFilter(eventFilter, fromBlock, toBlock)
      );
    }

    const getDiceDetails = createDiceSimilarityDetails(queryBitPositions);
    const scoredProducts = events.map((event) => {
      const bitPositions = uniqueBitPositions(
        decodeQgramBitPositions(event.args.bitPositions)
      );
      const diceDetails = getDiceDetails(bitPositions);
      return {
        commitment: event.args.commitment,
        bloomGroup: Number(event.args.bloomGroup),
        diceDetails,
        score: diceDetails.score
      };
    });
    scoredProducts.sort((left, right) => right.score - left.score);
    const matches = scoredProducts.filter(
      (item) => item.score * 100 >= activeThreshold
    );
    const displayedProducts = (matches.length ? matches : scoredProducts.slice(0, 5))
      .slice(0, 10);

    setStage("Reading fuzzy candidate product details");
    const fuzzyMatches = await Promise.all(displayedProducts.map(async (item) => {
      const record = await contract.getProduct(item.commitment);
      return {
        ...item,
        manufacturer: record.manufacturer,
        blockNumber: Number(record.createdBlock),
        matchesThreshold: item.score * 100 >= activeThreshold
      };
    }));

    const result = {
      method: `${source} fuzzy q-gram`,
      valid: matches.length > 0,
      elapsedMs: (performance.now() - started).toFixed(2),
      verificationGas: null,
      gasBreakdown: null,
      traceError: "",
      tracePending: true,
      queryQgramCount,
      totalBlockCount,
      candidateBlockCount: candidateBlocks.length,
      candidateReductionPercent,
      fuzzyThreshold: activeThreshold,
      totalNodesVisited,
      fuzzyMatches,
      note: `${candidateBlocks.length} of ${totalBlockCount} blocks passed on-chain Bloom screening.`
    };
    recordVerification(result);

    void (async () => {
      let verificationGas = 0n;
      let diagnosticGas = 0n;
      let operationGasTotals = Array(6).fill(0n);
      let screeningOverheadGas = 0n;
      let traceError = "";
      let traceMeasurementsAvailable = true;
      for (const screeningCall of screeningCalls) {
        const trace = await tryTraceContractCallGas(
          provider,
          contract,
          account,
          "getQgramCandidateBlocks",
          screeningCall
        );
        const diagnosticTrace = await tryTraceContractCallGas(
          provider,
          contract,
          account,
          "getQgramCandidateBlocksWithGasBreakdown",
          screeningCall
        );
        let diagnosticScreening;
        try {
          diagnosticScreening = await contract.getQgramCandidateBlocksWithGasBreakdown(
            ...screeningCall,
            { gasLimit: TEMP_VERIFICATION_GAS_LIMIT }
          );
        } catch (error) {
          traceMeasurementsAvailable = false;
          traceError = traceError || errorMessage(error);
          continue;
        }
        if (trace.error || diagnosticTrace.error) {
          traceMeasurementsAvailable = false;
          traceError = traceError || trace.error || diagnosticTrace.error;
          continue;
        }
        const gasByOperation = Array.from(
          diagnosticScreening.gasByOperation,
          (gas) => BigInt(gas)
        );
        const classifiedGas = gasByOperation.reduce(
          (total, gas) => total + gas,
          0n
        );
        if (classifiedGas > diagnosticTrace.gas) {
          traceMeasurementsAvailable = false;
          traceError = traceError || "Gas breakdown exceeded the diagnostic estimate.";
          continue;
        }
        verificationGas += trace.gas;
        diagnosticGas += diagnosticTrace.gas;
        operationGasTotals = operationGasTotals.map(
          (total, index) => total + gasByOperation[index]
        );
        screeningOverheadGas += diagnosticTrace.gas - classifiedGas;
      }

      setComparisonResults((previous) => {
        if (previous.fuzzy !== result) return previous;
        return {
          ...previous,
          fuzzy: {
            ...result,
            verificationGas: traceMeasurementsAvailable ? verificationGas.toString() : null,
            gasBreakdown: traceMeasurementsAvailable
              ? {
                  hierarchyNodeAccess: operationGasTotals[0].toString(),
                  bloomFilterStorageReads: operationGasTotals[1].toString(),
                  bitPositionCalculations: operationGasTotals[2].toString(),
                  membershipChecks: operationGasTotals[3].toString(),
                  thresholdEvaluation: operationGasTotals[4].toString(),
                  candidateCollection: operationGasTotals[5].toString(),
                  overhead: screeningOverheadGas.toString(),
                  diagnosticTotal: diagnosticGas.toString()
                }
              : null,
            traceError,
            tracePending: false
          }
        };
      });
    })();
  }

  async function verifyWithGroth16() {
    setVerification(null);
    setError("");
    setBusy(true);
    const started = performance.now();
    let stage = "Preparing proof input";
    try {
      const input = productCircuitInput(verifyProduct);
      console.log("Groth16 input shape:", {
          productNameChunk0: input.productNameChunk0,
          type: typeof input.productNameChunk0,
          isArray: Array.isArray(input.productNameChunk0)
      });
      const commitment = await calculateCommitment(input);
      const digest = bytes32(commitment);
      stage = "Reading product commitment";
      const record = await contract.getProduct(digest);
      if (!record.exists) {
        throw new Error("No registered product matches the details entered.");
      }
      const blockNumber = Number(record.createdBlock);
      const bloomGroup = Number(record.bloomGroup);
      stage = "Generating Groth16 proof";
      const generated = await createProductProof(input);
      if (BigInt(generated.commitment) !== BigInt(commitment)) {
        throw new Error("Proof circuit commitment did not match the locally computed commitment.");
      }
      const solidity = solidityProof(generated.proof);
      const publicSignals = [BigInt(generated.publicSignals[0])];
      stage = "Calling verifyProof";
      const valid = await contract.verifyProof.staticCall(
        digest,
        solidity.a,
        solidity.b,
        solidity.c,
        publicSignals,
        { gasLimit: TEMP_VERIFICATION_GAS_LIMIT }
      );
      const elapsedMs = (performance.now() - started).toFixed(2);
      stage = "Tracing verifyProof execution";
      const trace = await tryTraceContractCallGas(
        provider,
        contract,
        account,
        "verifyProof",
        [digest, solidity.a, solidity.b, solidity.c, publicSignals]
      );
      recordVerification({
        method: "Groth16-only",
        valid,
        elapsedMs,
        verificationGas: trace.gas?.toString() ?? null,
        traceError: trace.error,
        blockNumber,
        bloomGroup,
        note: valid
          ? "The proof that the entered private fields match the commitment verified."
          : "No registered product or the proof did not match."
      });
    } catch (caught) {
      logVerificationError("Groth16-only", stage, caught);
      setError(verificationErrorMessage(caught));
    } finally {
      setBusy(false);
    }
  }

  const isOwner = administrator && account.toLowerCase() === administrator.toLowerCase();
  const isRightNetwork = chainId === EXPECTED_CHAIN_ID;
  const received = products.filter(
    (item) => item.pendingDistributor.toLowerCase() === account.toLowerCase()
  );
  const owned = products.filter(
    (item) => item.currentOwner.toLowerCase() === account.toLowerCase()
  );

  return (
    <main className="page-shell">
      <header className="topbar">
        <div>
          <span className="eyebrow">Medicine custody research prototype</span>
          <h1>PharmaChain <span>Research</span></h1>
          <p>Local authenticated accounts · Manufacturer → Distributor · Commitments + Groth16</p>
        </div>
        {account && (
          <div className="account-session">
            <span>{username} · {shorten(account)}</span>
            <button className="secondary" onClick={signOut} disabled={busy}>Sign out</button>
          </div>
        )}
      </header>

      {error && <div className="banner error">{error}</div>}
      {notice && <div className="banner success">{notice}</div>}
      {!account && !authLoading && (
        <section className="panel auth-panel">
          <div className="section-title">
            <div><span className="step">LOGIN</span><h2>Sign in to PharmaChain</h2></div>
            <span className="muted">Local configured account</span>
          </div>
          <form className="inline-form" onSubmit={signIn}>
            <label>
              Username
              <input
                autoComplete="username"
                value={username}
                onChange={(event) => setUsername(event.target.value)}
                required
              />
            </label>
            <label>
              Password
              <input
                type="password"
                autoComplete="current-password"
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                required
              />
            </label>
            <button className="primary" disabled={busy}>
              {busy ? "Signing in…" : "Sign in"}
            </button>
          </form>
        </section>
      )}
      {account && !contract && (
        <div className="banner error">No deployed contract address found. Follow the setup/deploy steps in README.</div>
      )}
      {account && contract && !isRightNetwork && (
        <div className="banner error">Wrong network. Connect to the PharmaChain Python local chain.</div>
      )}

      {isOwner && contract && (
        <section className="panel">
          <div className="section-title">
            <div><span className="step">ADMIN</span><h2>Assign stakeholder roles</h2></div>
            <span className="muted">Contract deployer only</span>
          </div>
          <form className="inline-form" onSubmit={assignRole}>
            <label>
              Configured account
              <select
                value={adminAddress}
                onChange={(event) => setAdminAddress(event.target.value)}
                required
              >
                <option value="">Select a configured user</option>
                {configuredUsers.map((user) => (
                  <option key={user.address} value={user.address}>
                    {user.username} · {shorten(user.address)}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Role
              <select value={adminRole} onChange={(event) => setAdminRole(event.target.value)}>
                <option value="1">Manufacturer</option>
                <option value="2">Distributor</option>
                <option value="0">Remove role</option>
              </select>
            </label>
            <button className="secondary" disabled={busy}>Set role</button>
          </form>
        </section>
      )}

      {account && contract && !fuzzyThresholdConfigured &&
        (isOwner || role === 1 || role === 2) && (
        <section className="panel">
          <div className="section-title">
            <div><span className="step">FUZZY SEARCH</span><h2>Fuzzy match threshold</h2></div>
            <span className="muted">Set the shared threshold once · current default {fuzzyThreshold}%</span>
          </div>
          <p className="muted">
            The administrator, manufacturer, or distributor can set this threshold once. It applies to fuzzy matching for everyone and cannot be changed afterward.
          </p>
          <form className="inline-form" onSubmit={applyFuzzyThreshold}>
            <label>
              Minimum Dice similarity (%)
              <input
                type="number"
                min="1"
                max="100"
                step="1"
                value={selectedFuzzyThreshold}
                onChange={(event) => setSelectedFuzzyThreshold(event.target.value)}
              />
            </label>
            <button className="secondary" disabled={busy}>Apply threshold</button>
          </form>
        </section>
      )}

      {account && contract && (
        <section className="panel shortcut-panel">
          <div className="section-title">
            <div><span className="step">TOOLS</span><h2>Supply-chain management</h2></div>
          </div>
          <div className="shortcut-actions">
            {isOwner && (
              <button className="secondary" onClick={() => setActiveModal("batching")}>
                Block batching configuration
              </button>
            )}
            <button className="secondary" onClick={() => {
              setLedgerPage(0);
              setActiveModal("ledger");
              void loadLedgerPage(0);
            }}>
              On-chain product records
            </button>
            {role === 1 && (
              <button className="secondary" onClick={() => setActiveModal("transfer")}>
                Send a product to a distributor
              </button>
            )}
            {role === 1 && (
              <button className="secondary" onClick={() => setActiveModal("csv")}>
                Register products from CSV
              </button>
            )}
          </div>
        </section>
      )}

      {role === 1 && contract && (
        <section className="panel">
          <div className="section-title">
            <div><span className="step">01</span><h2>Manufacturer: register product</h2></div>
            <span className="role-pill manufacturer">Manufacturer</span>
          </div>
          <form onSubmit={registerProduct}>
            <ProductFields value={product} onChange={setProduct} />
            <div className="actions">
              <button className="primary" disabled={busy}>
                {busy ? "Submitting…" : "Commit product on-chain"}
              </button>
              <span className="muted">The transaction contains only the commitment.</span>
            </div>
          </form>
        </section>
      )}

      {role === 2 && (
        <section className="panel">
          <div className="section-title">
            <div><span className="step">01</span><h2>Distributor: incoming shipments</h2></div>
            <span className="role-pill distributor">Distributor</span>
          </div>
          {received.length === 0 ? (
            <p className="muted">No shipments are currently waiting for this wallet.</p>
          ) : received.map((item) => (
            <div className="product-row" key={item.commitment}>
              <div>
                <strong>{shorten(item.commitment)}</strong>
                <small>From {shorten(item.manufacturer)} · block {item.createdBlock}</small>
              </div>
              <button className="primary" disabled={busy} onClick={() => acceptShipment(item)}>
                Accept shipment
              </button>
            </div>
          ))}
          <h3 className="subheading">Accepted product commitments</h3>
          {owned.filter((item) => item.status === 2).map((item) => (
            <div className="product-row compact" key={item.commitment}>
              <code>{item.commitment}</code>
              <small>Received in block {item.createdBlock}</small>
            </div>
          ))}
        </section>
      )}

      {account && contract && (
        <section className="panel">
          <div className="section-title">
            <div><span className="step">VERIFY</span><h2>Verify the complete product details</h2></div>
          </div>
          <ProductFields value={verifyProduct} onChange={setVerifyProduct} />
          <div className="verify-actions">
            <button className="secondary" disabled={busy} onClick={verifyWithBloom}>Bloom-only</button>
            <button className="secondary" disabled={busy} onClick={verifyWithGroth16}>Groth16-only</button>
          </div>
          {verification && (
            <div className={`result-card ${verification.valid ? "valid" : "invalid"}`}>
              <strong>
                {verification.method.includes("fuzzy q-gram")
                  ? verification.valid
                    ? "FUZZY CANDIDATE(S) FOUND"
                    : "NO FUZZY CANDIDATE MET THE THRESHOLD"
                  : `${verification.method}: ${verification.valid ? "MATCH" : "NO MATCH"}`}
              </strong>
              <p>{verification.note}</p>
              {!verification.method.includes("fuzzy q-gram") && (
                <small>Overall verification time: {verification.elapsedMs} ms</small>
              )}
              {verification.blockNumber !== undefined && (
                <small>Registration block: {verification.blockNumber} · Bloom group: {verification.bloomGroup}</small>
              )}
              {verification.method.includes("fuzzy q-gram") && (
                <>
                  <div className="table-scroll verification-metrics">
                    <table>
                      <thead>
                        <tr><th>Metric</th><th>Result</th></tr>
                      </thead>
                      <tbody>
                        <tr>
                          <td>Q-gram block filters in tree</td>
                          <td>{verification.totalBlockCount.toLocaleString("en-US")}</td>
                        </tr>
                        <tr>
                          <td>Hierarchy nodes evaluated</td>
                          <td>{verification.totalNodesVisited.toLocaleString("en-US")}</td>
                        </tr>
                        <tr>
                          <td>Hierarchy traversal complexity</td>
                          <td><code>O(V)</code></td>
                        </tr>
                        <tr>
                          <td>Unique query q-grams</td>
                          <td>{verification.queryQgramCount.toLocaleString("en-US")}</td>
                        </tr>
                        <tr>
                          <td>Blocks passed screening</td>
                          <td>{verification.candidateBlockCount.toLocaleString("en-US")}</td>
                        </tr>
                        <tr>
                          <td>Candidate reduction</td>
                          <td>
                            {verification.candidateReductionPercent === null
                              ? "N/A"
                              : `${verification.candidateReductionPercent.toFixed(0)}%`}
                            {verification.totalBlockCount > 0 && (
                              <small>
                                (({verification.totalBlockCount} - {verification.candidateBlockCount}) /{" "}
                                {verification.totalBlockCount}) × 100
                              </small>
                            )}
                          </td>
                        </tr>
                        <tr>
                          <td>Overall verification time</td>
                          <td>{verification.elapsedMs} ms</td>
                        </tr>
                        <tr>
                          <td>Final Dice similarity</td>
                          <td>
                            {verification.fuzzyMatches.length > 0
                              ? `${(verification.fuzzyMatches[0].score * 100).toFixed(2)}%`
                              : "N/A"}
                          </td>
                        </tr>
                        <tr>
                          <td>Matching threshold</td>
                          <td>{verification.fuzzyThreshold}%</td>
                        </tr>
                      </tbody>
                    </table>
                  </div>
                  {verification.fuzzyMatches.length > 0 && (
                    <div className="table-scroll">
                      <table>
                        <thead><tr><th>Dice similarity calculation</th><th>Commitment</th><th>Manufacturer</th><th>Registration block</th><th>10-product group</th><th>Threshold</th></tr></thead>
                        <tbody>{verification.fuzzyMatches.map((item) => (
                          <tr key={item.commitment}>
                            <td>
                              <strong>{(item.score * 100).toFixed(2)}%</strong>
                              <small className="dice-equation">
                                2|A∩P| / (|A|+|P|) = 2×{item.diceDetails.intersectionCount}
                                / ({item.diceDetails.firstCount}+{item.diceDetails.secondCount})
                                = {(item.score * 100).toFixed(2)}%
                              </small>
                            </td>
                            <td><code>{shorten(item.commitment)}</code></td>
                            <td>{shorten(item.manufacturer)}</td>
                            <td>{item.blockNumber}</td>
                            <td>{item.bloomGroup}</td>
                            <td>{item.matchesThreshold ? "Met" : "Not met"}</td>
                          </tr>
                        ))}</tbody>
                      </table>
                    </div>
                  )}
                </>
              )}
              {verification.method === "Bloom-only" && (
                <small>On-chain complexity: <code>O(1)</code> (three Bloom bit checks).</small>
              )}
              {verification.method === "Groth16-only" && (
                <small>On-chain complexity: <code>O(1)</code>.</small>
              )}
            </div>
          )}
          {Object.keys(comparisonResults).length > 0 && (
            <div className="result-card">
              <strong>Verification performance comparison</strong>
              <div className="table-scroll">
                <table>
                  <thead>
                    <tr>
                      <th>Metric</th>
                      <th>Exact Bloom</th>
                      <th>Fuzzy Bloom</th>
                      <th>Groth16</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr>
                      <td>Computational complexity</td>
                      <td><code>O(1)</code></td>
                      <td>{comparisonResults.fuzzy
                        ? <code>O({comparisonResults.fuzzy.totalNodesVisited})</code>
                        : "Not measured"}</td>
                      <td><code>O(1)</code></td>
                    </tr>
                    <tr>
                      <td>EVM execution gas (gas units)</td>
                      <td>{comparisonResults.bloom?.verificationGas ?? "Not measured"}</td>
                      <td>{comparisonResults.fuzzy?.tracePending
                        ? "Collecting…"
                        : comparisonResults.fuzzy?.verificationGas ?? "Not measured"}</td>
                      <td>{comparisonResults.groth16?.verificationGas ?? "Not measured"}</td>
                    </tr>
                    <tr>
                      <td>End-to-end verification time</td>
                      <td>{comparisonResults.bloom ? `${comparisonResults.bloom.elapsedMs} ms` : "Not measured"}</td>
                      <td>{comparisonResults.fuzzy ? `${comparisonResults.fuzzy.elapsedMs} ms` : "Not measured"}</td>
                      <td>{comparisonResults.groth16 ? `${comparisonResults.groth16.elapsedMs} ms` : "Not measured"}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
              {["bloom", "fuzzy", "groth16"].map((method) =>
                comparisonResults[method]?.traceError ? (
                  <small key={method}>
                    {method} gas metrics unavailable: {comparisonResults[method].traceError}
                  </small>
                ) : null
              )}
            </div>
          )}
          {comparisonResults.fuzzy && (
            <div className="result-card">
                <strong>Fuzzy Bloom gas breakdown (instrumented diagnostics)</strong>
                <small>
                  The comparison estimates the normal screening function.
                  This diagnostic breakdown includes checkpoint overhead.
                </small>
                <div className="table-scroll">
                  <table>
                    <thead>
                      <tr>
                        <th>Operation</th>
                        <th>Description</th>
                        <th>Gas (units)</th>
                      </tr>
                    </thead>
                    <tbody>
                      <tr>
                        <td>Hierarchy node access</td>
                        <td>Tree traversal, branch selection, and node coordination</td>
                        <td>{comparisonResults.fuzzy.tracePending
                          ? "Collecting…"
                          : comparisonResults.fuzzy.gasBreakdown
                            ? BigInt(comparisonResults.fuzzy.gasBreakdown.hierarchyNodeAccess).toLocaleString("en-US")
                            : "Not measured"}</td>
                      </tr>
                      <tr>
                        <td>Q-gram hashing</td>
                        <td>Computed in the browser before on-chain screening</td>
                        <td>Off-chain</td>
                      </tr>
                      <tr>
                        <td>Bloom-filter storage reads</td>
                        <td>Reads Bloom-filter storage words for visited nodes</td>
                        <td>{comparisonResults.fuzzy.tracePending
                          ? "Collecting…"
                          : comparisonResults.fuzzy.gasBreakdown
                            ? BigInt(comparisonResults.fuzzy.gasBreakdown.bloomFilterStorageReads).toLocaleString("en-US")
                            : "Not measured"}</td>
                      </tr>
                      <tr>
                        <td>Bit-position calculations</td>
                        <td>Decodes packed positions and derives storage offsets; hash-to-position runs off-chain</td>
                        <td>{comparisonResults.fuzzy.tracePending
                          ? "Collecting…"
                          : comparisonResults.fuzzy.gasBreakdown
                            ? BigInt(comparisonResults.fuzzy.gasBreakdown.bitPositionCalculations).toLocaleString("en-US")
                            : "Not measured"}</td>
                      </tr>
                      <tr>
                        <td>Bloom-filter membership checks</td>
                        <td>Tests whether selected Bloom bits are set</td>
                        <td>{comparisonResults.fuzzy.tracePending
                          ? "Collecting…"
                          : comparisonResults.fuzzy.gasBreakdown
                            ? BigInt(comparisonResults.fuzzy.gasBreakdown.membershipChecks).toLocaleString("en-US")
                            : "Not measured"}</td>
                      </tr>
                      <tr>
                        <td>Threshold evaluation</td>
                        <td>Counts matches and checks the overlap threshold</td>
                        <td>{comparisonResults.fuzzy.tracePending
                          ? "Collecting…"
                          : comparisonResults.fuzzy.gasBreakdown
                            ? BigInt(comparisonResults.fuzzy.gasBreakdown.thresholdEvaluation).toLocaleString("en-US")
                            : "Not measured"}</td>
                      </tr>
                      <tr>
                        <td>Candidate collection</td>
                        <td>Selects passing blocks and builds the result array</td>
                        <td>{comparisonResults.fuzzy.tracePending
                          ? "Collecting…"
                          : comparisonResults.fuzzy.gasBreakdown
                            ? BigInt(comparisonResults.fuzzy.gasBreakdown.candidateCollection).toLocaleString("en-US")
                            : "Not measured"}</td>
                      </tr>
                      <tr>
                        <td>Validation and other overhead</td>
                        <td>Input validation, ABI handling, and remaining execution costs</td>
                        <td>{comparisonResults.fuzzy.tracePending
                          ? "Collecting…"
                          : comparisonResults.fuzzy.gasBreakdown
                            ? BigInt(comparisonResults.fuzzy.gasBreakdown.overhead).toLocaleString("en-US")
                            : "Not measured"}</td>
                      </tr>
                      <tr>
                            <td>Instrumented diagnostic execution gas</td>
                            <td>Gas for the checkpoint-enabled diagnostic call</td>
                            <td>{comparisonResults.fuzzy.tracePending
                              ? "Collecting…"
                              : comparisonResults.fuzzy.gasBreakdown
                                ? BigInt(comparisonResults.fuzzy.gasBreakdown.diagnosticTotal).toLocaleString("en-US")
                                : "Not measured"}</td>
                      </tr>
                    </tbody>
                  </table>
                </div>
            </div>
          )}
        </section>
      )}

      {account && role === 0 && !isOwner && contract && (
        <div className="banner info">
          This wallet has no stakeholder role. Ask the contract administrator at {shorten(administrator)} to assign Manufacturer or Distributor.
        </div>
      )}

      <footer>
        <span>Role: {ROLE_NAMES[role] || "Unknown"}</span>
        <span>Groth16 · Circom · Poseidon · 2048-bit Bloom groups (10 products each)</span>
      </footer>

      {activeModal === "batching" && (
        <Modal title="Block batching configuration" onClose={() => setActiveModal("")}>
          <p className="muted">Python local EVM · no time-based mining</p>
          <form className="inline-form modal-form" onSubmit={applyBatchSize}>
            <label>
              Minimum transactions per block
              <select
                value={selectedBatchSize}
                onChange={(event) => setSelectedBatchSize(event.target.value)}
              >
                {BATCH_SIZES.map((size) => <option key={size} value={size}>{size}</option>)}
              </select>
            </label>
            <button className="secondary" disabled={batchUpdating || Boolean(batchError)}>
              {batchUpdating ? "Applying…" : "Apply configuration"}
            </button>
          </form>
          {batchError && <div className="banner error">Batch miner: {batchError}</div>}
          <div className="batch-metrics">
            <div><small>Pending product registrations</small><strong>{batchStatus.pendingCount}</strong></div>
            <div><small>Required transaction count</small><strong>{batchStatus.minimumTransactions}</strong></div>
            <div><small>Remaining before mining</small><strong>{batchStatus.remainingTransactions}</strong></div>
          </div>
          <h3 className="subheading">Pending product registrations</h3>
          {batchStatus.pendingRegistrations.length === 0 ? (
            <p className="muted">No valid product-registration transactions are pending.</p>
          ) : batchStatus.pendingRegistrations.map((pending) => (
            <div className="product-row compact" key={pending.hash}>
              <div>
                <strong>Commitment {formatTransaction(pending.commitment)}</strong>
                <small>Transaction {pending.hash} · nonce {pending.nonce}</small>
              </div>
              <small>Manufacturer {shorten(pending.from)}</small>
            </div>
          ))}
          {batchStatus.lastBlock && (
            <div className="result-card valid">
              <strong>Newly mined block {batchStatus.lastBlock.number}</strong>
              <p>Block hash: <code>{batchStatus.lastBlock.hash}</code></p>
              <p>Transactions included in block: {batchStatus.lastBlock.transactionCount}</p>
              <p>Product registrations confirmed: {batchStatus.lastBlock.registrationCount}</p>
              {batchStatus.lastBlock.transactionHashes.length > 0 ? (
                <ul className="hash-list">
                  {batchStatus.lastBlock.transactionHashes.map((hash) => (
                    <li key={hash}><code>{hash}</code></li>
                  ))}
                </ul>
              ) : <small>No successful product-registration transactions were included in this block.</small>}
            </div>
          )}
        </Modal>
      )}

      {activeModal === "transfer" && role === 1 && (
        <Modal title="Send a product to a distributor" onClose={() => setActiveModal("")}>
          {owned.length === 0 ? (
            <p className="muted">No products currently owned by this wallet.</p>
          ) : owned.map((item) => (
            <div className="product-row" key={item.commitment}>
              <div>
                <strong>{shorten(item.commitment)}</strong>
                <small>Registered in block {item.createdBlock} · {STATUS_NAMES[item.status]}</small>
              </div>
              {item.status === 0 && (
                <form className="transfer-form" onSubmit={(event) => transferProduct(event, item)}>
                  <input
                    value={recipient}
                    onChange={(event) => setRecipient(event.target.value)}
                    placeholder="Distributor wallet address"
                    aria-label="Distributor wallet address"
                  />
                  <button className="secondary" disabled={busy}>Start shipment</button>
                </form>
              )}
            </div>
          ))}
        </Modal>
      )}

      {activeModal === "csv" && role === 1 && contract && (
        <Modal title="Register products from CSV" onClose={() => setActiveModal("")}>
          <div className="ledger-actions">
            <a className="text-button" href="/samples/sample_products.csv" download>
              Download CSV example
            </a>
          </div>
          <p className="muted">
            Import product fields using the same commitment process as the form.
            Each row is independently signed by the local backend for this authenticated manufacturer account.
            Imports support up to {MAX_CSV_ROWS.toLocaleString("en-US")} product rows and CSV files smaller than 100 MB.
          </p>
          <form onSubmit={registerProductsCsv}>
            <label>
              Product CSV file
              <input
                ref={csvInputRef}
                type="file"
                accept=".csv,text/csv"
                onChange={(event) => setCsvFile(event.target.files?.[0] || null)}
                disabled={busy}
                required
              />
            </label>
            {csvFile && <small className="muted">Selected: {csvFile.name}</small>}
            <div className="actions">
              <button className="secondary" disabled={busy || !csvFile}>
                {busy ? "Submitting CSV…" : "Validate and submit CSV"}
              </button>
              <span className="muted">Required columns: {CSV_HEADERS.join(", ")}.</span>
            </div>
          </form>
          {csvFailures.length > 0 && (
            <div className="csv-failure-list">
              <h3>Failed CSV records</h3>
              {csvFailures.map((failure) => (
                <div className="csv-failure" key={`${failure.rowNumber}-${failure.commitment || "none"}`}>
                  <strong>CSV row {failure.rowNumber}</strong>
                  <small>Reason: {failure.reason}</small>
                  {failure.commitment && <code>Commitment: {failure.commitment}</code>}
                  {failure.product && (
                    <code>
                      {failure.product.productName} | {failure.product.manufacturerName} |
                      {" "}{failure.product.dosageForm} | {failure.product.manufacturingDate} |
                      {" "}{failure.product.expiryDate} | {failure.product.price}
                    </code>
                  )}
                </div>
              ))}
            </div>
          )}
        </Modal>
      )}

      {activeModal === "ledger" && account && contract && (
        <Modal title="On-chain product records" onClose={() => setActiveModal("")}>
          <div className="ledger-actions">
            <button className="text-button" onClick={() => loadLedgerPage(ledgerPage)} disabled={busy}>Refresh</button>
          </div>
          {ledgerProducts.length === 0 ? <p className="muted">No products registered yet.</p> : (
            <div className="table-scroll">
              <table>
                <thead>
                  <tr>
                    <th>Commitment</th>
                    <th>Manufacturer</th>
                    <th>Current owner</th>
                    <th>Status</th>
                    <th>Registration block</th>
                    <th>Bloom group</th>
                    <th>Bloom bits</th>
                  </tr>
                </thead>
                <tbody>
                  {ledgerProducts.map((item) => {
                    const key = item.commitment.toLowerCase();
                    const details = ledgerBloomDetails[key];
                    const expanded = expandedLedgerBloomCommitment === key;
                    return (
                      <React.Fragment key={item.commitment}>
                        <tr>
                          <td><code>{shorten(item.commitment)}</code></td>
                          <td>{shorten(item.manufacturer)}</td>
                          <td>{shorten(item.currentOwner)}</td>
                          <td>{STATUS_NAMES[item.status]}</td>
                          <td>{item.createdBlock}</td>
                          <td>Group {item.bloomGroup}</td>
                          <td>
                            <button
                              className="text-button"
                              onClick={() => toggleLedgerBloomDetails(item)}
                            >
                              {expanded ? "Hide details" : "Show details"}
                            </button>
                          </td>
                        </tr>
                        {expanded && (
                          <tr>
                            <td colSpan={7} className="bloom-detail-cell">
                              <div className="bloom-detail">
                                <h3>Product commitment Bloom filter</h3>
                                <p>
                                  Shared {COMMITMENT_BLOOM_BITS.toLocaleString("en-US")}-bit
                                  filter for 10-product group {item.bloomGroup}. This
                                  commitment maps to positions:{" "}
                                  {details?.commitmentBitPositions
                                    ? details.commitmentBitPositions.join(", ")
                                    : "loading…"}
                                </p>
                                <h3>Registration transaction q-gram Bloom filter</h3>
                                <p>
                                  The block-level filter has {QGRAM_BLOOM_FILTER_SIZE.toLocaleString("en-US")} bits.
                                  This transaction contributes three positions per q-gram;
                                  the block filter is shared with other q-gram registrations
                                  in block {item.createdBlock}.
                                </p>
                                {details?.loading && (
                                  <p className="muted">Loading the transaction q-gram event…</p>
                                )}
                                {details?.error && (
                                  <p className="banner error">{details.error}</p>
                                )}
                                {details && !details.loading && !details.error && (
                                  details.bitPositions.length === 0 ? (
                                    <p className="muted">
                                      No product Bloom bit positions were recorded for this registration.
                                    </p>
                                  ) : (
                                    <>
                                      <p className="muted">
                                        Transaction <code>{details.transactionHash}</code> ·{" "}
                                        {details.qgramCount} q-grams contributed{" "}
                                        {details.bitPositions.length} distinct positions.
                                      </p>
                                      <div className="bloom-position-list">
                                        {details.bitPositions.join(", ")}
                                      </div>
                                    </>
                                  )
                                )}
                              </div>
                            </td>
                          </tr>
                        )}
                      </React.Fragment>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
          <div className="actions">
            <button
              className="secondary"
              disabled={busy || ledgerPage === 0}
              onClick={() => loadLedgerPage(ledgerPage - 1)}
            >
              Previous
            </button>
            <span className="muted">
              Page {ledgerPage + 1} · {ledgerPageTotal.toLocaleString("en-US")} records
            </span>
            <button
              className="secondary"
              disabled={busy || (ledgerPage + 1) * COMMITMENT_PAGE_SIZE >= ledgerPageTotal}
              onClick={() => loadLedgerPage(ledgerPage + 1)}
            >
              Next
            </button>
          </div>
          <p className="privacy-footnote">
            Product names, manufacturer names, dosage forms, dates, and prices are not stored in this contract or in a database.
          </p>
        </Modal>
      )}
    </main>
  );
}

export default App;
