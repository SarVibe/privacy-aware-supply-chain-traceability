pragma circom 2.1.6;

include "circomlib/circuits/poseidon.circom";
include "circomlib/circuits/bitify.circom";
include "circomlib/circuits/comparators.circom";

template ProductCommitment() {
    signal input productNameChunk0;
    signal input productNameChunk1;
    signal input productNameLength;
    signal input manufacturerNameChunk0;
    signal input manufacturerNameChunk1;
    signal input manufacturerNameLength;
    signal input dosageForm;
    signal input manufacturingDate;
    signal input expiryDate;
    signal input priceCents;
    signal input salt;
    signal output commitment;

    component productNameChunk0Bits = Num2Bits(248);
    productNameChunk0Bits.in <== productNameChunk0;
    component productNameChunk1Bits = Num2Bits(248);
    productNameChunk1Bits.in <== productNameChunk1;
    component productNameLengthBits = Num2Bits(6);
    productNameLengthBits.in <== productNameLength;
    component productNameLengthMin = LessThan(6);
    productNameLengthMin.in[0] <== productNameLength;
    productNameLengthMin.in[1] <== 1;
    productNameLengthMin.out === 0;
    component productNameLengthMax = LessThan(6);
    productNameLengthMax.in[0] <== productNameLength;
    productNameLengthMax.in[1] <== 63;
    productNameLengthMax.out === 1;
    component productNameChunk0ByteActive[31];
    component productNameChunk1ByteActive[31];
    for (var productNameByte = 0; productNameByte < 31; productNameByte++) {
        productNameChunk0ByteActive[productNameByte] = LessThan(6);
        productNameChunk0ByteActive[productNameByte].in[0] <== productNameByte;
        productNameChunk0ByteActive[productNameByte].in[1] <== productNameLength;
        productNameChunk1ByteActive[productNameByte] = LessThan(6);
        productNameChunk1ByteActive[productNameByte].in[0] <== 31 + productNameByte;
        productNameChunk1ByteActive[productNameByte].in[1] <== productNameLength;
        for (var productNameBit = 0; productNameBit < 8; productNameBit++) {
            productNameChunk0Bits.out[productNameByte * 8 + productNameBit]
                * (1 - productNameChunk0ByteActive[productNameByte].out) === 0;
            productNameChunk1Bits.out[productNameByte * 8 + productNameBit]
                * (1 - productNameChunk1ByteActive[productNameByte].out) === 0;
        }
    }

    component manufacturerNameChunk0Bits = Num2Bits(248);
    manufacturerNameChunk0Bits.in <== manufacturerNameChunk0;
    component manufacturerNameChunk1Bits = Num2Bits(248);
    manufacturerNameChunk1Bits.in <== manufacturerNameChunk1;
    component manufacturerNameLengthBits = Num2Bits(6);
    manufacturerNameLengthBits.in <== manufacturerNameLength;
    component manufacturerNameLengthMin = LessThan(6);
    manufacturerNameLengthMin.in[0] <== manufacturerNameLength;
    manufacturerNameLengthMin.in[1] <== 1;
    manufacturerNameLengthMin.out === 0;
    component manufacturerNameLengthMax = LessThan(6);
    manufacturerNameLengthMax.in[0] <== manufacturerNameLength;
    manufacturerNameLengthMax.in[1] <== 63;
    manufacturerNameLengthMax.out === 1;
    component manufacturerNameChunk0ByteActive[31];
    component manufacturerNameChunk1ByteActive[31];
    for (var manufacturerNameByte = 0; manufacturerNameByte < 31; manufacturerNameByte++) {
        manufacturerNameChunk0ByteActive[manufacturerNameByte] = LessThan(6);
        manufacturerNameChunk0ByteActive[manufacturerNameByte].in[0] <== manufacturerNameByte;
        manufacturerNameChunk0ByteActive[manufacturerNameByte].in[1] <== manufacturerNameLength;
        manufacturerNameChunk1ByteActive[manufacturerNameByte] = LessThan(6);
        manufacturerNameChunk1ByteActive[manufacturerNameByte].in[0] <== 31 + manufacturerNameByte;
        manufacturerNameChunk1ByteActive[manufacturerNameByte].in[1] <== manufacturerNameLength;
        for (var manufacturerNameBit = 0; manufacturerNameBit < 8; manufacturerNameBit++) {
            manufacturerNameChunk0Bits.out[manufacturerNameByte * 8 + manufacturerNameBit]
                * (1 - manufacturerNameChunk0ByteActive[manufacturerNameByte].out) === 0;
            manufacturerNameChunk1Bits.out[manufacturerNameByte * 8 + manufacturerNameBit]
                * (1 - manufacturerNameChunk1ByteActive[manufacturerNameByte].out) === 0;
        }
    }

    component dosageBits = Num2Bits(4);
    dosageBits.in <== dosageForm;
    component validDosage = LessThan(4);
    validDosage.in[0] <== dosageForm;
    validDosage.in[1] <== 14;
    validDosage.out === 1;

    component manufacturingDateBits = Num2Bits(32);
    manufacturingDateBits.in <== manufacturingDate;
    component expiryDateBits = Num2Bits(32);
    expiryDateBits.in <== expiryDate;

    component priceBits = Num2Bits(64);
    priceBits.in <== priceCents;
    component saltBits = Num2Bits(248);
    saltBits.in <== salt;

    component expiryAfterManufacture = LessThan(32);
    expiryAfterManufacture.in[0] <== manufacturingDate;
    expiryAfterManufacture.in[1] <== expiryDate;
    expiryAfterManufacture.out === 1;

    component hash = Poseidon(11);
    hash.inputs[0] <== productNameChunk0;
    hash.inputs[1] <== productNameChunk1;
    hash.inputs[2] <== productNameLength;
    hash.inputs[3] <== manufacturerNameChunk0;
    hash.inputs[4] <== manufacturerNameChunk1;
    hash.inputs[5] <== manufacturerNameLength;
    hash.inputs[6] <== dosageForm;
    hash.inputs[7] <== manufacturingDate;
    hash.inputs[8] <== expiryDate;
    hash.inputs[9] <== priceCents;
    hash.inputs[10] <== salt;
    commitment <== hash.out;
}

component main = ProductCommitment();
