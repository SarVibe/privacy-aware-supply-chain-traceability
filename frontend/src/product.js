import { keccak256, solidityPackedKeccak256, toUtf8Bytes } from "ethers";
import { poseidon11 } from "poseidon-lite";

export const DOSAGE_FORMS = [
  "Tablet",
  "Syrup",
  "Capsule",
  "Cream",
  "Injection",
  "Drops",
  "Gel",
  "Inhaler",
  "Ointment",
  "Other",
  "Powder",
  "Solution",
  "Spray",
  "Suspension"
];
export const QGRAM_BLOOM_FILTER_SIZE = 32768;
const QGRAM_BLOOM_PROBE_COUNT = 3;
const TEXT_CHUNK_BYTES = 31;
const MAX_TEXT_BYTES = TEXT_CHUNK_BYTES * 2;

export function textToFields(value, label) {
  const bytes = new TextEncoder().encode(value.trim());
  if (bytes.length === 0 || bytes.length > MAX_TEXT_BYTES) {
    throw new Error(`${label} must contain between 1 and ${MAX_TEXT_BYTES} UTF-8 bytes.`);
  }
  const toField = (chunk) => chunk.reduce(
    (field, byte, index) => field + (BigInt(byte) << BigInt(index * 8)),
    0n
  );
  return {
    chunk0: toField(bytes.slice(0, TEXT_CHUNK_BYTES)),
    chunk1: toField(bytes.slice(TEXT_CHUNK_BYTES)),
    length: bytes.length
  };
}

export function priceToCents(value) {
  if (!/^\d{1,15}(\.\d{1,2})?$/.test(value)) {
    throw new Error("Price must be a non-negative amount with up to 2 decimal places.");
  }
  const [whole, fraction = ""] = value.split(".");
  const cents = BigInt(whole) * 100n + BigInt(fraction.padEnd(2, "0"));
  if (cents >= 1n << 64n) {
    throw new Error("Price is too large.");
  }
  return cents;
}

export function dateToUnixSeconds(value, label) {
  const parsed = new Date(`${value}T00:00:00.000Z`);
  const seconds = Math.floor(parsed.getTime() / 1000);
  if (!Number.isFinite(seconds) || seconds < 0 || seconds >= 2 ** 32) {
    throw new Error(`${label} is invalid or out of range.`);
  }
  return BigInt(seconds);
}

export function productCircuitInput(product) {
  const manufacturingDate = dateToUnixSeconds(product.manufacturingDate, "Manufacturing date");
  const expiryDate = dateToUnixSeconds(product.expiryDate, "Expiry date");
  if (expiryDate <= manufacturingDate) {
    throw new Error("Expiry date must be later than manufacturing date.");
  }
  const dosageFormIndex = DOSAGE_FORMS.indexOf(product.dosageForm);
  if (dosageFormIndex === -1) {
    throw new Error(`Dosage form must be one of: ${DOSAGE_FORMS.join(", ")}.`);
  }
  const productName = textToFields(product.productName, "Product name");
  const manufacturerName = textToFields(product.manufacturerName, "Manufacturer name");
  return {
    productNameChunk0: productName.chunk0.toString(),
    productNameChunk1: productName.chunk1.toString(),
    productNameLength: productName.length.toString(),
    manufacturerNameChunk0: manufacturerName.chunk0.toString(),
    manufacturerNameChunk1: manufacturerName.chunk1.toString(),
    manufacturerNameLength: manufacturerName.length.toString(),
    dosageForm: dosageFormIndex.toString(),
    manufacturingDate: manufacturingDate.toString(),
    expiryDate: expiryDate.toString(),
    priceCents: priceToCents(product.price).toString(),
    salt: "0"
  };
}

export function productQgramHashes(product) {
  const fields = [
    product.productName,
    product.manufacturerName,
    product.dosageForm,
    product.manufacturingDate,
    product.expiryDate,
    priceToCents(product.price).toString()
  ];
  const normalized = fields.map((value) => value.trim().toLowerCase()).join("|");
  const characters = Array.from(normalized);
  const qgrams = new Set();
  for (let index = 0; index <= characters.length - 3; index += 1) {
    qgrams.add(keccak256(toUtf8Bytes(characters.slice(index, index + 3).join(""))));
  }
  return [...qgrams].sort();
}

export function productQgramBitPositionGroups(product) {
  return productQgramHashes(product).map((qgramHash) =>
    Array.from({ length: QGRAM_BLOOM_PROBE_COUNT }, (_, seed) =>
      Number(
        BigInt(
          solidityPackedKeccak256(
            ["bytes32", "uint8"],
            [qgramHash, seed]
          )
        ) % BigInt(QGRAM_BLOOM_FILTER_SIZE)
      )
    )
  );
}

export function encodeQgramBitPositionGroups(groups) {
  if (!Array.isArray(groups) || groups.length > 256) {
    throw new Error("Q-gram bit positions must contain at most 256 groups.");
  }
  const encoded = [];
  for (const group of groups) {
    if (!Array.isArray(group) || group.length !== QGRAM_BLOOM_PROBE_COUNT) {
      throw new Error("Each q-gram must have exactly three Bloom bit positions.");
    }
    for (const position of group) {
      if (
        !Number.isInteger(position) ||
        position < 0 ||
        position >= QGRAM_BLOOM_FILTER_SIZE
      ) {
        throw new Error("Q-gram Bloom bit positions must be between 0 and 32767.");
      }
      encoded.push(position.toString(16).padStart(4, "0"));
    }
  }
  return `0x${encoded.join("")}`;
}

export function decodeQgramBitPositions(encoded) {
  if (typeof encoded !== "string" || !/^0x(?:[0-9a-f]{12})*$/i.test(encoded)) {
    throw new Error("Invalid packed q-gram Bloom bit positions.");
  }
  const hex = encoded.slice(2);
  const positions = [];
  for (let offset = 0; offset < hex.length; offset += 4) {
    const position = Number.parseInt(hex.slice(offset, offset + 4), 16);
    if (position >= QGRAM_BLOOM_FILTER_SIZE) {
      throw new Error("Packed q-gram Bloom bit position is out of range.");
    }
    positions.push(position);
  }
  return positions;
}

export function uniqueBitPositions(positions) {
  return [...new Set(positions)].sort((left, right) => left - right);
}

export function createDiceSimilarityDetails(firstValues) {
  const normalize = (value) => typeof value === "string" ? value.toLowerCase() : value;
  const first = new Set(firstValues.map(normalize));
  return (secondValues) => {
    const second = new Set(secondValues.map(normalize));
    let intersection = 0;
    for (const value of first) {
      if (second.has(value)) intersection += 1;
    }
    const denominator = first.size + second.size;
    return {
      firstCount: first.size,
      secondCount: second.size,
      intersectionCount: intersection,
      score: denominator === 0 ? 1 : (2 * intersection) / denominator
    };
  };
}

export function createDiceSimilarity(firstValues) {
  const getDetails = createDiceSimilarityDetails(firstValues);
  return (secondValues) => getDetails(secondValues).score;
}

export function diceSimilarity(firstValues, secondValues) {
  return createDiceSimilarity(firstValues)(secondValues);
}

export async function calculateCommitment(circuitInput) {
  const values = [
    circuitInput.productNameChunk0,
    circuitInput.productNameChunk1,
    circuitInput.productNameLength,
    circuitInput.manufacturerNameChunk0,
    circuitInput.manufacturerNameChunk1,
    circuitInput.manufacturerNameLength,
    circuitInput.dosageForm,
    circuitInput.manufacturingDate,
    circuitInput.expiryDate,
    circuitInput.priceCents,
    circuitInput.salt
  ].map((value) => BigInt(value));
  return poseidon11(values).toString();
}

export function formatPrice(cents) {
  const value = BigInt(cents);
  return `${value / 100n}.${(value % 100n).toString().padStart(2, "0")}`;
}
