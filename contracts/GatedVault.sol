// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

interface IERC20 {
    function balanceOf(address account) external view returns (uint256);
}

/// @title GatedVault: a tUSD8 wallet an AI agent can spend from only with a payee-checked approval.
/// @notice The owner (a person) funds the vault and names an agent and a gate. The agent can pay out only by
/// presenting an EIP-712 approval signed by the gate for that exact payee, amount and deadline, once. The gate
/// signs only after its off-chain checks approve the payment (Confirmation of Payee, look-alike and
/// redirect detection, limits), and the approval carries the SHA-256 of the gate's signed receipt, so every
/// payment on chain points to the decision behind it. A manipulated agent cannot pay a payee the gate held,
/// cannot raise the amount, cannot replay an approval and cannot move funds to itself.
contract GatedVault {
    address public immutable owner;
    address public immutable token;
    address public gate;
    address public agent;
    uint256 public maxPerPayment;
    bool public paused;

    mapping(uint256 => bool) public nonceUsed;

    bytes32 public constant APPROVAL_TYPEHASH =
        keccak256("Approval(address to,uint256 amount,bytes32 decisionHash,uint256 nonce,uint256 deadline)");
    bytes32 private constant DOMAIN_TYPEHASH =
        keccak256("EIP712Domain(string name,string version,uint256 chainId,address verifyingContract)");
    bytes32 private constant NAME_HASH = keccak256("GatedVault");
    bytes32 private constant VERSION_HASH = keccak256("1");
    // secp256k1 n / 2: signatures with a larger s are malleable and refused.
    uint256 private constant HALF_N = 0x7FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF5D576E7357A4501DDFE92F46681B20A0;

    event Paid(address indexed to, uint256 amount, bytes32 indexed decisionHash, uint256 nonce, address by);
    event Withdrawn(uint256 amount);
    event GateSet(address gate);
    event AgentSet(address agent);
    event MaxPerPaymentSet(uint256 amount);
    event PausedSet(bool paused);

    error NotOwner();
    error NotAgentOrOwner();
    error IsPaused();
    error BadPayee();
    error BadAmount();
    error Expired();
    error NonceUsed();
    error BadSignature();
    error TransferFailed();

    modifier onlyOwner() {
        if (msg.sender != owner) revert NotOwner();
        _;
    }

    constructor(address token_, address gate_, address agent_, uint256 maxPerPayment_) {
        if (token_ == address(0) || gate_ == address(0)) revert BadPayee();
        owner = msg.sender;
        token = token_;
        gate = gate_;
        agent = agent_;
        maxPerPayment = maxPerPayment_;
        emit GateSet(gate_);
        emit AgentSet(agent_);
        emit MaxPerPaymentSet(maxPerPayment_);
    }

    function domainSeparator() public view returns (bytes32) {
        return keccak256(abi.encode(DOMAIN_TYPEHASH, NAME_HASH, VERSION_HASH, block.chainid, address(this)));
    }

    function approvalDigest(address to, uint256 amount, bytes32 decisionHash, uint256 nonce, uint256 deadline)
        public
        view
        returns (bytes32)
    {
        bytes32 structHash = keccak256(abi.encode(APPROVAL_TYPEHASH, to, amount, decisionHash, nonce, deadline));
        return keccak256(abi.encodePacked("\x19\x01", domainSeparator(), structHash));
    }

    /// @notice Pay `amount` (token base units) to `to`, with the gate's signature over exactly these values.
    function pay(
        address to,
        uint256 amount,
        bytes32 decisionHash,
        uint256 nonce,
        uint256 deadline,
        uint8 v,
        bytes32 r,
        bytes32 s
    ) external {
        if (msg.sender != agent && msg.sender != owner) revert NotAgentOrOwner();
        if (paused) revert IsPaused();
        if (to == address(0) || to == address(this) || to == agent) revert BadPayee();
        if (amount == 0 || amount > maxPerPayment) revert BadAmount();
        if (block.timestamp > deadline) revert Expired();
        if (nonceUsed[nonce]) revert NonceUsed();
        if (uint256(s) > HALF_N) revert BadSignature();
        address signer = ecrecover(approvalDigest(to, amount, decisionHash, nonce, deadline), v, r, s);
        if (signer == address(0) || signer != gate) revert BadSignature();
        nonceUsed[nonce] = true;
        _transfer(to, amount);
        emit Paid(to, amount, decisionHash, nonce, msg.sender);
    }

    /// @notice The owner can always take funds back, to the owner only.
    function withdraw(uint256 amount) external onlyOwner {
        _transfer(owner, amount);
        emit Withdrawn(amount);
    }

    function setGate(address gate_) external onlyOwner {
        if (gate_ == address(0)) revert BadPayee();
        gate = gate_;
        emit GateSet(gate_);
    }

    function setAgent(address agent_) external onlyOwner {
        agent = agent_;
        emit AgentSet(agent_);
    }

    function setMaxPerPayment(uint256 amount) external onlyOwner {
        maxPerPayment = amount;
        emit MaxPerPaymentSet(amount);
    }

    function setPaused(bool paused_) external onlyOwner {
        paused = paused_;
        emit PausedSet(paused_);
    }

    function balance() external view returns (uint256) {
        return IERC20(token).balanceOf(address(this));
    }

    function _transfer(address to, uint256 amount) private {
        // Works with tokens that return true and with tokens that return nothing.
        (bool ok, bytes memory data) = token.call(abi.encodeWithSelector(0xa9059cbb, to, amount));
        if (!ok || (data.length != 0 && !abi.decode(data, (bool)))) revert TransferFailed();
    }
}
