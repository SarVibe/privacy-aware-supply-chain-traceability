// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import "./IGroth16Verifier.sol";

contract PharmaSupplyChain {
    enum StakeholderRole {
        None,
        Manufacturer,
        Distributor
    }

    enum ProductStatus {
        Registered,
        InTransit,
        Delivered
    }

    struct ProductRecord {
        address manufacturer;
        address currentOwner;
        address pendingDistributor;
        uint64 createdBlock;
        uint64 bloomGroup;
        ProductStatus status;
        bool exists;
    }

    struct FuzzyVerificationRecord {
        address verifier;
        uint64 timestamp;
        bytes32 queryHash;
        uint256 totalBlocks;
        uint256 nodesVisited;
        uint256 candidateCount;
    }

    struct QgramScreenQuery {
        bytes packedPositions;
        uint256 queryQgramCount;
        uint256 minimumMatches;
        uint256 firstBlockIndex;
        uint256 endBlockIndex;
    }

    struct QgramGasBreakdown {
        uint256 hierarchyNodeAccessGas;
        uint256 bloomFilterStorageReadGas;
        uint256 bitPositionCalculationGas;
        uint256 membershipCheckGas;
        uint256 thresholdEvaluationGas;
        uint256 candidateCollectionGas;
    }

    struct QgramScreenTraversal {
        uint256[] nodeStack;
        uint256[] candidateBlocks;
        uint256 stackLength;
        uint256 candidateCount;
        uint256 nodesVisited;
        QgramGasBreakdown gasBreakdown;
    }

    struct QgramScreenResult {
        uint256[] candidateBlocks;
        uint256 totalBlocks;
        uint256 nodesVisited;
        QgramGasBreakdown gasBreakdown;
    }

    uint256 private constant BLOOM_WORDS = 8;
    uint256 private constant BLOOM_BITS = BLOOM_WORDS * 256;
    // Q-gram hashes are already Keccak outputs. Three derived positions are
    // probed per q-gram during block-level Bloom screening.
    uint256 private constant QGRAM_BLOOM_WORDS = 128;
    uint256 private constant QGRAM_BLOOM_BITS = QGRAM_BLOOM_WORDS * 256;
    uint256 private constant MAX_QGRAMS = 256;
    uint256 private constant MAX_QGRAM_BLOCKS_PER_SCREEN_CALL = 16;
    uint256 public constant BLOOM_GROUP_SIZE = 10;

    address public immutable administrator;
    IGroth16Verifier public immutable verifier;
    uint8 public fuzzyThresholdPercent = 90;
    bool public fuzzyThresholdConfigured;
    uint256 public fuzzyVerificationCount;

    mapping(address => StakeholderRole) public stakeholderRoles;
    mapping(bytes32 => ProductRecord) private products;
    mapping(uint256 => FuzzyVerificationRecord) public fuzzyVerificationRecords;
    mapping(uint256 => uint256[BLOOM_WORDS]) private groupBloomFilters;
    mapping(uint256 => uint256[QGRAM_BLOOM_WORDS]) private blockQgramBloomFilters;
    mapping(uint256 => bool) private hasQgramBloomBlock;
    mapping(uint256 => uint256) private qgramBloomBlockIndices;
    mapping(uint256 => mapping(uint256 => uint256[QGRAM_BLOOM_WORDS]))
        private qgramTreeBloomFilters;
    uint256[] private qgramBloomBlockNumbers;
    uint256 private qgramBloomTreeDepth;
    bytes32[] private productCommitments;

    event StakeholderRoleUpdated(address indexed stakeholder, StakeholderRole role);
    event ProductRegistered(
        bytes32 indexed commitment,
        address indexed manufacturer,
        uint256 indexed blockNumber,
        uint256 bloomGroup
    );
    event ProductQgramBitPositions(
        bytes32 indexed commitment,
        uint256 indexed bloomGroup,
        uint256 indexed blockNumber,
        bytes bitPositions
    );
    event FuzzyVerificationRecorded(
        uint256 indexed verificationId,
        address indexed verifier,
        bytes32 indexed queryHash,
        uint256 totalBlocks,
        uint256 nodesVisited,
        uint256[] candidateBlocks
    );
    event ShipmentInitiated(
        bytes32 indexed commitment,
        address indexed manufacturer,
        address indexed distributor
    );
    event ShipmentAccepted(
        bytes32 indexed commitment,
        address indexed distributor,
        uint256 timestamp
    );

    modifier onlyAdministrator() {
        require(msg.sender == administrator, "Only administrator");
        _;
    }

    modifier onlyManufacturer() {
        require(
            stakeholderRoles[msg.sender] == StakeholderRole.Manufacturer,
            "Manufacturer role required"
        );
        _;
    }

    modifier onlyDistributor() {
        require(
            stakeholderRoles[msg.sender] == StakeholderRole.Distributor,
            "Distributor role required"
        );
        _;
    }

    constructor(address verifierAddress) {
        require(verifierAddress != address(0), "Verifier cannot be zero");
        administrator = msg.sender;
        verifier = IGroth16Verifier(verifierAddress);
    }

    function setStakeholderRole(
        address stakeholder,
        StakeholderRole role
    ) external onlyAdministrator {
        require(stakeholder != address(0), "Stakeholder cannot be zero");
        stakeholderRoles[stakeholder] = role;
        emit StakeholderRoleUpdated(stakeholder, role);
    }

    function registerProduct(bytes32 commitment) external onlyManufacturer {
        _registerProduct(commitment, new bytes(0));
    }

    function registerProduct(
        bytes32 commitment,
        bytes calldata qgramBitPositions
    ) external onlyManufacturer {
        _validateQgramBitPositions(qgramBitPositions);
        _registerProduct(commitment, qgramBitPositions);
    }

    function _registerProduct(
        bytes32 commitment,
        bytes memory qgramBitPositions
    ) private {
        require(commitment != bytes32(0), "Commitment cannot be zero");
        require(!products[commitment].exists, "Product already registered");

        uint64 registrationBlock = uint64(block.number);
        uint64 bloomGroup = uint64(productCommitments.length / BLOOM_GROUP_SIZE + 1);
        products[commitment] = ProductRecord({
            manufacturer: msg.sender,
            currentOwner: msg.sender,
            pendingDistributor: address(0),
            createdBlock: registrationBlock,
            bloomGroup: bloomGroup,
            status: ProductStatus.Registered,
            exists: true
        });
        productCommitments.push(commitment);
        _addToGroupBloom(bloomGroup, commitment);

        emit ProductRegistered(commitment, msg.sender, block.number, bloomGroup);
        if (qgramBitPositions.length > 0) {
            uint256 blockIndex;
            uint256 previousTreeDepth = qgramBloomTreeDepth;
            bool newQgramBlock = !hasQgramBloomBlock[block.number];
            if (newQgramBlock) {
                blockIndex = qgramBloomBlockNumbers.length;
                hasQgramBloomBlock[block.number] = true;
                qgramBloomBlockIndices[block.number] = blockIndex + 1;
                qgramBloomBlockNumbers.push(block.number);
            } else {
                blockIndex = qgramBloomBlockIndices[block.number] - 1;
            }
            _addToBlockQgramBloom(block.number, qgramBitPositions);
            for (uint256 level = 1; level <= previousTreeDepth; level++) {
                _addToQgramTreeNode(
                    level,
                    blockIndex >> level,
                    qgramBitPositions
                );
            }
            if (newQgramBlock) {
                uint256 newTreeDepth = _qgramTreeDepth(
                    qgramBloomBlockNumbers.length
                );
                if (newTreeDepth > previousTreeDepth) {
                    _mergeQgramTreeNode(newTreeDepth, 0);
                    qgramBloomTreeDepth = newTreeDepth;
                }
            }
            emit ProductQgramBitPositions(
                commitment,
                bloomGroup,
                block.number,
                qgramBitPositions
            );
        }
    }

    function setFuzzyThresholdPercent(uint8 threshold) external {
        require(
            msg.sender == administrator ||
                stakeholderRoles[msg.sender] != StakeholderRole.None,
            "Authorized stakeholder required"
        );
        require(!fuzzyThresholdConfigured, "Fuzzy threshold already configured");
        require(threshold > 0 && threshold <= 100, "Threshold must be 1-100");
        fuzzyThresholdPercent = threshold;
        fuzzyThresholdConfigured = true;
    }

    // minimumMatches is ceil(|A| * blockThreshold / 100) for block-level screening:
    // |A intersect B| / |A| >= blockThreshold.
    function getQgramCandidateBlocks(
        bytes calldata queryQgramBitPositions,
        uint256 minimumMatches,
        uint256 firstBlockIndex,
        uint256 blockLimit
    ) external view returns (
        uint256[] memory candidateBlocks,
        uint256 totalBlocks,
        uint256 nodesVisited
    ) {
        QgramScreenResult memory result = _getQgramCandidateBlocks(
            queryQgramBitPositions,
            minimumMatches,
            firstBlockIndex,
            blockLimit,
            false
        );
        return (result.candidateBlocks, result.totalBlocks, result.nodesVisited);
    }

    function getQgramCandidateBlocksWithGasBreakdown(
        bytes calldata queryQgramBitPositions,
        uint256 minimumMatches,
        uint256 firstBlockIndex,
        uint256 blockLimit
    ) external view returns (
        uint256[] memory candidateBlocks,
        uint256 totalBlocks,
        uint256 nodesVisited,
        uint256[6] memory gasByOperation
    ) {
        QgramScreenResult memory result = _getQgramCandidateBlocks(
            queryQgramBitPositions,
            minimumMatches,
            firstBlockIndex,
            blockLimit,
            true
        );
        gasByOperation[0] = result.gasBreakdown.hierarchyNodeAccessGas;
        gasByOperation[1] = result.gasBreakdown.bloomFilterStorageReadGas;
        gasByOperation[2] = result.gasBreakdown.bitPositionCalculationGas;
        gasByOperation[3] = result.gasBreakdown.membershipCheckGas;
        gasByOperation[4] = result.gasBreakdown.thresholdEvaluationGas;
        gasByOperation[5] = result.gasBreakdown.candidateCollectionGas;
        return (
            result.candidateBlocks,
            result.totalBlocks,
            result.nodesVisited,
            gasByOperation
        );
    }

    function verifyQgramAndRecord(
        bytes calldata queryQgramBitPositions,
        uint256 minimumMatches
    ) external returns (
        uint256 verificationId,
        uint256[] memory candidateBlocks,
        uint256 totalBlocks,
        uint256 nodesVisited
    ) {
        require(
            msg.sender == administrator ||
                stakeholderRoles[msg.sender] != StakeholderRole.None,
            "Authorized stakeholder required"
        );
        _validateQgramBitPositions(queryQgramBitPositions);
        uint256 queryQgramCount = queryQgramBitPositions.length / 6;
        require(
            queryQgramCount > 0 && queryQgramCount <= MAX_QGRAMS,
            "Invalid query q-gram count"
        );
        require(minimumMatches > 0, "Minimum matches must be positive");

        totalBlocks = qgramBloomBlockNumbers.length;
        candidateBlocks = new uint256[](totalBlocks);
        uint256 candidateCount;
        for (
            uint256 firstBlockIndex;
            firstBlockIndex < totalBlocks;
            firstBlockIndex += MAX_QGRAM_BLOCKS_PER_SCREEN_CALL
        ) {
            QgramScreenResult memory page = _getQgramCandidateBlocks(
                queryQgramBitPositions,
                minimumMatches,
                firstBlockIndex,
                MAX_QGRAM_BLOCKS_PER_SCREEN_CALL,
                false
            );
            nodesVisited += page.nodesVisited;
            for (
                uint256 candidateIndex;
                candidateIndex < page.candidateBlocks.length;
                candidateIndex++
            ) {
                candidateBlocks[candidateCount++] =
                    page.candidateBlocks[candidateIndex];
            }
        }
        _resizeCandidateBlocks(candidateBlocks, candidateCount);

        verificationId = ++fuzzyVerificationCount;
        bytes32 queryHash = keccak256(queryQgramBitPositions);
        fuzzyVerificationRecords[verificationId] = FuzzyVerificationRecord({
            verifier: msg.sender,
            timestamp: uint64(block.timestamp),
            queryHash: queryHash,
            totalBlocks: totalBlocks,
            nodesVisited: nodesVisited,
            candidateCount: candidateCount
        });
        emit FuzzyVerificationRecorded(
            verificationId,
            msg.sender,
            queryHash,
            totalBlocks,
            nodesVisited,
            candidateBlocks
        );
    }

    function _getQgramCandidateBlocks(
        bytes calldata queryQgramBitPositions,
        uint256 minimumMatches,
        uint256 firstBlockIndex,
        uint256 blockLimit,
        bool measureGas
    ) private view returns (QgramScreenResult memory result) {
        _validateQgramBitPositions(queryQgramBitPositions);
        uint256 queryQgramCount = queryQgramBitPositions.length / 6;
        require(
            queryQgramCount > 0 &&
                queryQgramCount <= MAX_QGRAMS,
            "Invalid query q-gram count"
        );
        require(minimumMatches > 0, "Minimum matches must be positive");
        require(
            blockLimit > 0 &&
                blockLimit <= MAX_QGRAM_BLOCKS_PER_SCREEN_CALL,
            "Invalid block screen range"
        );

        result.totalBlocks = qgramBloomBlockNumbers.length;
        result.candidateBlocks = new uint256[](0);
        if (
            minimumMatches > queryQgramCount ||
            firstBlockIndex >= result.totalBlocks
        ) {
            return result;
        }

        uint256 endBlockIndex = firstBlockIndex + blockLimit;
        if (endBlockIndex > result.totalBlocks) endBlockIndex = result.totalBlocks;
        uint256 screenStartGas;
        if (measureGas) screenStartGas = gasleft();
        (
            result.candidateBlocks,
            result.nodesVisited,
            result.gasBreakdown
        ) = _screenQgramTreePage(
            queryQgramBitPositions,
            minimumMatches,
            firstBlockIndex,
            endBlockIndex,
            measureGas
        );
        if (measureGas) {
            result.gasBreakdown.hierarchyNodeAccessGas =
                screenStartGas -
                gasleft() -
                result.gasBreakdown.bloomFilterStorageReadGas -
                result.gasBreakdown.bitPositionCalculationGas -
                result.gasBreakdown.membershipCheckGas -
                result.gasBreakdown.thresholdEvaluationGas -
                result.gasBreakdown.candidateCollectionGas;
        }
    }

    function _screenQgramTreePage(
        bytes calldata packedPositions,
        uint256 minimumMatches,
        uint256 firstBlockIndex,
        uint256 endBlockIndex,
        bool measureGas
    ) private view returns (
        uint256[] memory candidateBlocks,
        uint256 nodesVisited,
        QgramGasBreakdown memory gasBreakdown
    ) {
        QgramScreenQuery memory query = QgramScreenQuery({
            packedPositions: packedPositions,
            queryQgramCount: packedPositions.length / 6,
            minimumMatches: minimumMatches,
            firstBlockIndex: firstBlockIndex,
            endBlockIndex: endBlockIndex
        });
        uint256 treeDepth = qgramBloomTreeDepth;
        QgramScreenTraversal memory traversal;
        traversal.candidateBlocks = new uint256[](
            endBlockIndex - firstBlockIndex
        );
        traversal.nodesVisited = 1;
        if (!_queryQgramMatchesNode(
            query,
            traversal,
            treeDepth,
            0,
            measureGas
        )) {
            uint256 collectionStartGas;
            if (measureGas) collectionStartGas = gasleft();
            _resizeCandidateBlocks(traversal.candidateBlocks, 0);
            if (measureGas) {
                traversal.gasBreakdown.candidateCollectionGas +=
                    collectionStartGas -
                    gasleft();
            }
            return (
                traversal.candidateBlocks,
                traversal.nodesVisited,
                traversal.gasBreakdown
            );
        }

        if (treeDepth == 0) {
            uint256 collectionStartGas;
            if (measureGas) collectionStartGas = gasleft();
            traversal.candidateBlocks[0] = qgramBloomBlockNumbers[0];
            _resizeCandidateBlocks(traversal.candidateBlocks, 1);
            if (measureGas) {
                traversal.gasBreakdown.candidateCollectionGas +=
                    collectionStartGas -
                    gasleft();
            }
            return (
                traversal.candidateBlocks,
                traversal.nodesVisited,
                traversal.gasBreakdown
            );
        }

        uint256 stackCapacity =
            (endBlockIndex - firstBlockIndex) * 2 + treeDepth * 2 + 2;
        traversal.nodeStack = new uint256[](stackCapacity);
        traversal.stackLength = 1;
        traversal.nodeStack[0] = treeDepth;

        while (traversal.stackLength > 0) {
            uint256 node = traversal.nodeStack[--traversal.stackLength];
            _visitQgramTreeNodeChildren(query, traversal, node, measureGas);
        }

        uint256 collectionStartGas;
        if (measureGas) collectionStartGas = gasleft();
        _resizeCandidateBlocks(
            traversal.candidateBlocks,
            traversal.candidateCount
        );
        if (measureGas) {
            traversal.gasBreakdown.candidateCollectionGas +=
                collectionStartGas -
                gasleft();
        }
        candidateBlocks = traversal.candidateBlocks;
        nodesVisited = traversal.nodesVisited;
        gasBreakdown = traversal.gasBreakdown;
    }

    function _resizeCandidateBlocks(
        uint256[] memory candidateBlocks,
        uint256 candidateCount
    ) private pure {
        assembly ("memory-safe") {
            mstore(candidateBlocks, candidateCount)
        }
    }

    function _visitQgramTreeNodeChildren(
        QgramScreenQuery memory query,
        QgramScreenTraversal memory traversal,
        uint256 node,
        bool measureGas
    ) private view {
        uint256 childLevel = (node & 0xff) - 1;
        uint256 nodeIndex = node >> 8;
        for (uint256 childOffset = 2; childOffset > 0; childOffset--) {
            uint256 childIndex = nodeIndex * 2 + childOffset - 1;
            uint256 childStart = childIndex << childLevel;
            uint256 childEnd = childStart + (uint256(1) << childLevel);
            if (
                childStart >= query.endBlockIndex ||
                childEnd <= query.firstBlockIndex
            ) {
                continue;
            }

            traversal.nodesVisited++;
            if (!_queryQgramMatchesNode(
                query,
                traversal,
                childLevel,
                childIndex,
                measureGas
            )) {
                continue;
            }
            if (childLevel == 0) {
                uint256 collectionStartGas;
                if (measureGas) collectionStartGas = gasleft();
                traversal.candidateBlocks[traversal.candidateCount] =
                    qgramBloomBlockNumbers[childIndex];
                traversal.candidateCount++;
                if (measureGas) {
                    traversal.gasBreakdown.candidateCollectionGas +=
                        collectionStartGas -
                        gasleft();
                }
            } else {
                traversal.nodeStack[traversal.stackLength++] =
                    (childIndex << 8) | childLevel;
            }
        }
    }

    function transferToDistributor(
        bytes32 commitment,
        address distributor
    ) external onlyManufacturer {
        ProductRecord storage product = products[commitment];
        require(product.exists, "Product does not exist");
        require(product.manufacturer == msg.sender, "Not original manufacturer");
        require(product.status == ProductStatus.Registered, "Product not transferable");
        require(
            stakeholderRoles[distributor] == StakeholderRole.Distributor,
            "Recipient must be a distributor"
        );
        require(distributor != msg.sender, "Cannot transfer to yourself");

        product.pendingDistributor = distributor;
        product.status = ProductStatus.InTransit;
        emit ShipmentInitiated(commitment, msg.sender, distributor);
    }

    function acceptShipment(bytes32 commitment) external onlyDistributor {
        ProductRecord storage product = products[commitment];
        require(product.exists, "Product does not exist");
        require(product.status == ProductStatus.InTransit, "Product not in transit");
        require(product.pendingDistributor == msg.sender, "Not the assigned distributor");

        product.currentOwner = msg.sender;
        product.pendingDistributor = address(0);
        product.status = ProductStatus.Delivered;
        emit ShipmentAccepted(commitment, msg.sender, block.timestamp);
    }

    function getProduct(
        bytes32 commitment
    )
        external
        view
        returns (
            address manufacturer,
            address currentOwner,
            address pendingDistributor,
            uint64 createdBlock,
            uint64 bloomGroup,
            ProductStatus status,
            bool exists
        )
    {
        ProductRecord storage product = products[commitment];
        return (
            product.manufacturer,
            product.currentOwner,
            product.pendingDistributor,
            product.createdBlock,
            product.bloomGroup,
            product.status,
            product.exists
        );
    }

    function getProductCommitments() external view returns (bytes32[] memory) {
        return productCommitments;
    }

    function getProductCommitmentCount() external view returns (uint256) {
        return productCommitments.length;
    }

    function getProductCommitmentsPage(
        uint256 offset,
        uint256 limit
    ) external view returns (bytes32[] memory commitments, uint256 total) {
        require(limit > 0 && limit <= 1000, "Invalid commitment page size");
        total = productCommitments.length;
        if (offset >= total) {
            return (new bytes32[](0), total);
        }
        uint256 end = offset + limit;
        if (end > total) end = total;
        commitments = new bytes32[](end - offset);
        for (uint256 index = offset; index < end; index++) {
            commitments[index - offset] = productCommitments[index];
        }
    }

    function mightContain(
        uint256 bloomGroup,
        bytes32 commitment
    ) public view returns (bool) {
        uint256 first = uint256(keccak256(abi.encode(commitment))) % BLOOM_BITS;
        uint256 second =
            uint256(keccak256(abi.encodePacked(commitment, uint8(1)))) %
            BLOOM_BITS;
        uint256 third =
            uint256(keccak256(abi.encodePacked(commitment, uint8(2)))) %
            BLOOM_BITS;
        return
            _bitIsSet(bloomGroup, first) &&
            _bitIsSet(bloomGroup, second) &&
            _bitIsSet(bloomGroup, third);
    }

    function verifyProof(
        bytes32 commitment,
        uint256[2] calldata a,
        uint256[2][2] calldata b,
        uint256[2] calldata c,
        uint256[1] calldata publicSignals
    ) external view returns (bool) {
        if (!products[commitment].exists) return false;
        if (publicSignals[0] != uint256(commitment)) return false;
        return verifier.verifyProof(a, b, c, publicSignals);
    }

    function verifyHybrid(
        bytes32 commitment,
        uint256 bloomGroup,
        uint256[2] calldata a,
        uint256[2][2] calldata b,
        uint256[2] calldata c,
        uint256[1] calldata publicSignals
    ) external view returns (bool) {
        ProductRecord storage product = products[commitment];
        if (!product.exists || product.bloomGroup != bloomGroup) return false;
        if (!mightContain(bloomGroup, commitment)) return false;
        if (publicSignals[0] != uint256(commitment)) return false;
        return verifier.verifyProof(a, b, c, publicSignals);
    }

    function _addToGroupBloom(uint256 bloomGroup, bytes32 commitment) private {
        uint256 first = uint256(keccak256(abi.encode(commitment))) % BLOOM_BITS;
        uint256 second =
            uint256(keccak256(abi.encodePacked(commitment, uint8(1)))) %
            BLOOM_BITS;
        uint256 third =
            uint256(keccak256(abi.encodePacked(commitment, uint8(2)))) %
            BLOOM_BITS;
        _setBit(bloomGroup, first);
        _setBit(bloomGroup, second);
        _setBit(bloomGroup, third);
    }

    function _validateQgramBitPositions(
        bytes calldata qgramBitPositions
    ) private pure {
        require(
            qgramBitPositions.length % 6 == 0,
            "Invalid q-gram bit-position encoding"
        );
        require(
            qgramBitPositions.length / 6 <= MAX_QGRAMS,
            "Too many q-grams"
        );
        for (
            uint256 offset;
            offset < qgramBitPositions.length;
            offset += 2
        ) {
            require(
                _readCalldataBitPosition(qgramBitPositions, offset) <
                    QGRAM_BLOOM_BITS,
                "Q-gram bit position out of range"
            );
        }
    }

    function _readCalldataBitPosition(
        bytes calldata packedPositions,
        uint256 byteOffset
    ) private pure returns (uint256 position) {
        assembly ("memory-safe") {
            position := shr(
                240,
                calldataload(add(packedPositions.offset, byteOffset))
            )
        }
    }

    function _queryQgramMatchesNode(
        QgramScreenQuery memory query,
        QgramScreenTraversal memory traversal,
        uint256 level,
        uint256 nodeIndex,
        bool measureGas
    ) private view returns (bool) {
        uint256 matches;
        for (
            uint256 queryIndex;
            queryIndex < query.queryQgramCount;
            queryIndex++
        ) {
            uint256 positionOffset;
            uint256 bitIndex1;
            uint256 bitIndex2;
            uint256 bitIndex3;
            if (measureGas) {
                uint256 calculationStartGas = gasleft();
                positionOffset = queryIndex * 6;
                bitIndex1 = _readMemoryBitPosition(
                    query.packedPositions,
                    positionOffset
                );
                bitIndex2 = _readMemoryBitPosition(
                    query.packedPositions,
                    positionOffset + 2
                );
                bitIndex3 = _readMemoryBitPosition(
                    query.packedPositions,
                    positionOffset + 4
                );
                traversal.gasBreakdown.bitPositionCalculationGas +=
                    calculationStartGas -
                    gasleft();
            } else {
                positionOffset = queryIndex * 6;
                bitIndex1 = _readMemoryBitPosition(
                    query.packedPositions,
                    positionOffset
                );
                bitIndex2 = _readMemoryBitPosition(
                    query.packedPositions,
                    positionOffset + 2
                );
                bitIndex3 = _readMemoryBitPosition(
                    query.packedPositions,
                    positionOffset + 4
                );
            }
            if (
                _qgramNodeBitIsSet(
                    level,
                    nodeIndex,
                    bitIndex1,
                    traversal.gasBreakdown,
                    measureGas
                ) &&
                _qgramNodeBitIsSet(
                    level,
                    nodeIndex,
                    bitIndex2,
                    traversal.gasBreakdown,
                    measureGas
                ) &&
                _qgramNodeBitIsSet(
                    level,
                    nodeIndex,
                    bitIndex3,
                    traversal.gasBreakdown,
                    measureGas
                )
            ) {
                uint256 thresholdStartGas;
                if (measureGas) thresholdStartGas = gasleft();
                matches++;
                bool thresholdReached = matches >= query.minimumMatches;
                if (measureGas) {
                    traversal.gasBreakdown.thresholdEvaluationGas +=
                        thresholdStartGas -
                        gasleft();
                }
                if (thresholdReached) return true;
            }
        }
        return false;
    }

    function _readMemoryBitPosition(
        bytes memory packedPositions,
        uint256 byteOffset
    ) private pure returns (uint256) {
        return
            (uint256(uint8(packedPositions[byteOffset])) << 8) |
            uint256(uint8(packedPositions[byteOffset + 1]));
    }

    function _addToBlockQgramBloom(
        uint256 blockNumber,
        bytes memory qgramBitPositions
    ) private {
        for (uint256 offset; offset < qgramBitPositions.length; offset += 6) {
            uint256 bitIndex1 = _readMemoryBitPosition(
                qgramBitPositions,
                offset
            );
            uint256 bitIndex2 = _readMemoryBitPosition(
                qgramBitPositions,
                offset + 2
            );
            uint256 bitIndex3 = _readMemoryBitPosition(
                qgramBitPositions,
                offset + 4
            );
            blockQgramBloomFilters[blockNumber][bitIndex1 / 256] |=
                (uint256(1) << (bitIndex1 % 256));
            blockQgramBloomFilters[blockNumber][bitIndex2 / 256] |=
                (uint256(1) << (bitIndex2 % 256));
            blockQgramBloomFilters[blockNumber][bitIndex3 / 256] |=
                (uint256(1) << (bitIndex3 % 256));
        }
    }

    function _addToQgramTreeNode(
        uint256 level,
        uint256 nodeIndex,
        bytes memory qgramBitPositions
    ) private {
        for (uint256 offset; offset < qgramBitPositions.length; offset += 2) {
            uint256 bitIndex = _readMemoryBitPosition(qgramBitPositions, offset);
            qgramTreeBloomFilters[level][nodeIndex][bitIndex / 256] |=
                uint256(1) << (bitIndex % 256);
        }
    }

    function _mergeQgramTreeNode(uint256 level, uint256 nodeIndex) private {
        uint256 childLevel = level - 1;
        uint256 firstChildIndex = nodeIndex * 2;
        for (uint256 wordIndex; wordIndex < QGRAM_BLOOM_WORDS; wordIndex++) {
            qgramTreeBloomFilters[level][nodeIndex][wordIndex] =
                _qgramNodeWord(childLevel, firstChildIndex, wordIndex) |
                _qgramNodeWord(childLevel, firstChildIndex + 1, wordIndex);
        }
    }

    function _qgramNodeWord(
        uint256 level,
        uint256 nodeIndex,
        uint256 wordIndex
    ) private view returns (uint256) {
        if (level == 0) {
            uint256 blockNumber = qgramBloomBlockNumbers[nodeIndex];
            return blockQgramBloomFilters[blockNumber][wordIndex];
        }
        return qgramTreeBloomFilters[level][nodeIndex][wordIndex];
    }

    function _qgramNodeBitIsSet(
        uint256 level,
        uint256 nodeIndex,
        uint256 bitIndex,
        QgramGasBreakdown memory gasBreakdown,
        bool measureGas
    ) private view returns (bool) {
        uint256 wordIndex;
        uint256 bitOffset;
        uint256 bitMask;
        if (measureGas) {
            uint256 calculationStartGas = gasleft();
            wordIndex = bitIndex / 256;
            bitOffset = bitIndex % 256;
            bitMask = uint256(1) << bitOffset;
            gasBreakdown.bitPositionCalculationGas +=
                calculationStartGas -
                gasleft();
        } else {
            wordIndex = bitIndex / 256;
            bitOffset = bitIndex % 256;
            bitMask = uint256(1) << bitOffset;
        }

        uint256 bloomWord;
        if (measureGas) {
            uint256 storageReadStartGas = gasleft();
            bloomWord = _qgramNodeWord(level, nodeIndex, wordIndex);
            gasBreakdown.bloomFilterStorageReadGas +=
                storageReadStartGas -
                gasleft();
        } else {
            bloomWord = _qgramNodeWord(level, nodeIndex, wordIndex);
        }

        if (measureGas) {
            uint256 membershipStartGas = gasleft();
            bool bitIsSet = (bloomWord & bitMask) != 0;
            gasBreakdown.membershipCheckGas +=
                membershipStartGas -
                gasleft();
            return bitIsSet;
        }
        return (bloomWord & bitMask) != 0;
    }

    function _qgramTreeDepth(uint256 blockCount) private pure returns (uint256 depth) {
        uint256 capacity = 1;
        while (capacity < blockCount) {
            capacity <<= 1;
            depth++;
        }
    }

    function _setBit(uint256 bloomGroup, uint256 bitIndex) private {
        groupBloomFilters[bloomGroup][bitIndex / 256] |=
            uint256(1) <<
            (bitIndex % 256);
    }



    function _bitIsSet(
        uint256 bloomGroup,
        uint256 bitIndex
    ) private view returns (bool) {
        return
            (groupBloomFilters[bloomGroup][bitIndex / 256] &
                (uint256(1) << (bitIndex % 256))) != 0;
    }
}
