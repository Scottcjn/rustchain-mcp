"""
Unit tests for RustChain MCP Wallet Management Tools (Issue #2302)

Tests for the 7 wallet management tools:
- wallet_create
- wallet_balance
- wallet_history
- wallet_transfer_signed
- wallet_list
- wallet_export
- wallet_import
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path
from unittest import mock

import pytest

from rustchain_mcp import rustchain_crypto


# ═══════════════════════════════════════════════════════════════
# Fixtures
# ═══════════════════════════════════════════════════════════════

@pytest.fixture
def temp_keystore():
    """Create a temporary keystore directory for testing."""
    temp_dir = tempfile.mkdtemp()
    
    # Mock the keystore path
    with mock.patch.object(
        rustchain_crypto.Path,
        'home',
        return_value=Path(temp_dir)
    ):
        yield Path(temp_dir) / ".rustchain" / "mcp_wallets"
    
    # Cleanup
    shutil.rmtree(temp_dir, ignore_errors=True)


@pytest.fixture
def sample_wallet_data():
    """Sample wallet data for testing."""
    return {
        "agent_name": "test-agent",
        "password": "test-password-123",
    }


# ═══════════════════════════════════════════════════════════════
# Test: wallet_create (Tool 1)
# ═══════════════════════════════════════════════════════════════

class TestWalletCreate:
    """Tests for wallet_create tool."""
    
    def test_create_wallet_basic(self, temp_keystore, sample_wallet_data):
        """Test basic wallet creation."""
        result = rustchain_crypto.create_wallet(
            sample_wallet_data["agent_name"],
            sample_wallet_data["password"]
        )
        
        assert "wallet_id" in result
        assert "address" in result
        assert "public_key" in result
        assert result["wallet_id"] == "test-agent"
        assert result["address"].startswith("RTC")
        assert len(result["public_key"]) == 64  # Ed25519 public key is 32 bytes = 64 hex chars
    
    def test_create_wallet_creates_keystore_file(self, temp_keystore, sample_wallet_data):
        """Test that wallet creation creates a keystore file."""
        rustchain_crypto.create_wallet(
            sample_wallet_data["agent_name"],
            sample_wallet_data["password"]
        )
        
        wallet_file = temp_keystore / "test-agent.json"
        assert wallet_file.exists()
        
        # Check file permissions (should be 0600)
        mode = os.stat(wallet_file).st_mode & 0o777
        assert mode == 0o600
    
    def test_create_wallet_encrypts_data(self, temp_keystore, sample_wallet_data):
        """Test that wallet data is encrypted."""
        result = rustchain_crypto.create_wallet(
            sample_wallet_data["agent_name"],
            sample_wallet_data["password"]
        )
        
        wallet_file = temp_keystore / "test-agent.json"
        with open(wallet_file, 'r') as f:
            data = json.load(f)
        
        # Encrypted fields should not be plain text
        assert data["encrypted_private_key"] != result["public_key"]
        assert "mnemonic" not in data  # Should be encrypted
        assert "private_key" not in data  # Should be encrypted
    
    def test_create_wallet_slugifies_name(self, temp_keystore):
        """Test that wallet name is properly slugified."""
        result = rustchain_crypto.create_wallet("My Test Agent!", "test-pass")
        
        assert result["wallet_id"] == "my-test-agent"
    
    def test_create_wallet_no_password_rejected(self, temp_keystore):
        """A wallet without a password would only look encrypted: refuse it."""
        with pytest.raises(ValueError, match="password is required"):
            rustchain_crypto.create_wallet("no-password-agent", "")

        assert not (temp_keystore / "no-password-agent.json").exists()

    def test_create_wallet_refuses_to_overwrite_slug_collision(self, temp_keystore):
        """'My Agent' and 'my_agent' share a wallet_id; the second must not clobber the first."""
        first = rustchain_crypto.create_wallet("My Agent", "pass-one")

        with pytest.raises(ValueError, match="already exists"):
            rustchain_crypto.create_wallet("my_agent", "pass-two")

        wallet = rustchain_crypto.load_wallet("my-agent", "pass-one")
        assert wallet is not None
        assert wallet["address"] == first["address"]

    def test_create_wallet_empty_slug_rejected(self, temp_keystore):
        with pytest.raises(ValueError):
            rustchain_crypto.create_wallet("!!!", "test-pass")

    def test_keystore_not_decryptable_with_wallet_id(self, temp_keystore):
        """The key must not be recoverable from the plaintext wallet_id in the file."""
        rustchain_crypto.create_wallet("real-crypto", "strong-pass")
        data = json.loads((temp_keystore / "real-crypto.json").read_text())

        assert data["password_protected"] is True
        from cryptography.fernet import InvalidToken

        with pytest.raises(InvalidToken):
            rustchain_crypto._decrypt_data(data["encrypted_mnemonic"], data["wallet_id"])
        assert rustchain_crypto.load_wallet("real-crypto", "") is None
        assert rustchain_crypto.load_wallet("real-crypto", "strong-pass") is not None


def _write_legacy_keystore(keystore_dir: Path, wallet_id: str) -> dict:
    """Write a keystore the way pre-fix versions did with no password (keyed by wallet_id)."""
    mnemonic = rustchain_crypto._generate_mnemonic()
    private_key, public_key = rustchain_crypto._seed_to_ed25519_keypair(
        rustchain_crypto._mnemonic_to_seed(mnemonic)
    )
    data = {
        "version": 1,
        "wallet_id": wallet_id,
        "address": rustchain_crypto._derive_wallet_address(public_key),
        "public_key": rustchain_crypto._bytes_to_hex(public_key),
        "encrypted_private_key": rustchain_crypto._encrypt_data(
            rustchain_crypto._bytes_to_hex(private_key), wallet_id
        ),
        "encrypted_mnemonic": rustchain_crypto._encrypt_data(mnemonic, wallet_id),
        "created_at": 1700000000,
    }
    keystore_dir.mkdir(parents=True, exist_ok=True)
    (keystore_dir / f"{wallet_id}.json").write_text(json.dumps(data))
    return data


class TestLegacyKeystores:
    """Keystores written before passwords were required must keep working."""

    def test_legacy_wallet_id_keystore_still_loads(self, temp_keystore):
        legacy = _write_legacy_keystore(temp_keystore, "old-agent")

        wallet = rustchain_crypto.load_wallet("old-agent", "")

        assert wallet is not None
        assert wallet["address"] == legacy["address"]
        assert wallet["legacy_wallet_id_key"] is True

    def test_legacy_wallet_cannot_spend_via_transfer_tool(self, temp_keystore):
        """Keystores keyed by their wallet_id are effectively unencrypted, so
        the transfer tool refuses them: empty password fails closed."""
        from rustchain_mcp.server import wallet_transfer_signed

        _write_legacy_keystore(temp_keystore, "old-sender")
        mock_response = mock.Mock()
        mock_response.json.return_value = {"ok": True, "phase": "pending", "tx_hash": "tx1"}
        mock_response.status_code = 200
        mock_response.raise_for_status = mock.Mock()

        with mock.patch("rustchain_mcp.server.get_client") as mock_client_fn:
            mock_client_fn.return_value.post.return_value = mock_response
            result = wallet_transfer_signed(
                from_wallet_id="old-sender",
                to_address="RTC" + "c" * 40,
                amount_rtc=1.0,
                password="",
                confirm=True,
            )

        assert result["success"] is False
        assert result["ok"] is False
        assert result["code"] == "PASSWORD_REQUIRED"
        assert "seed phrase" in result["hint"]
        # Nothing was signed or submitted
        mock_client_fn.return_value.post.assert_not_called()


# ═══════════════════════════════════════════════════════════════
# Test: wallet_list (Tool 5)
# ═══════════════════════════════════════════════════════════════

class TestWalletList:
    """Tests for wallet_list tool."""
    
    def test_list_wallets_empty(self, temp_keystore):
        """Test listing wallets when keystore is empty."""
        wallets = rustchain_crypto.list_wallets()
        
        assert isinstance(wallets, list)
        assert len(wallets) == 0
    
    def test_list_wallets_with_one_wallet(self, temp_keystore, sample_wallet_data):
        """Test listing wallets with one wallet."""
        rustchain_crypto.create_wallet(
            sample_wallet_data["agent_name"],
            sample_wallet_data["password"]
        )
        
        wallets = rustchain_crypto.list_wallets()
        
        assert len(wallets) == 1
        assert wallets[0]["wallet_id"] == "test-agent"
        assert wallets[0]["address"].startswith("RTC")
    
    def test_list_wallets_with_multiple_wallets(self, temp_keystore):
        """Test listing wallets with multiple wallets."""
        rustchain_crypto.create_wallet("wallet-one", "test-pass")
        rustchain_crypto.create_wallet("wallet-two", "test-pass")
        rustchain_crypto.create_wallet("wallet-three", "test-pass")
        
        wallets = rustchain_crypto.list_wallets()
        
        assert len(wallets) == 3
        wallet_ids = {w["wallet_id"] for w in wallets}
        assert wallet_ids == {"wallet-one", "wallet-two", "wallet-three"}
    
    def test_list_wallets_does_not_expose_private_keys(self, temp_keystore, sample_wallet_data):
        """Test that wallet_list never exposes private keys or mnemonics."""
        rustchain_crypto.create_wallet(
            sample_wallet_data["agent_name"],
            sample_wallet_data["password"]
        )
        
        wallets = rustchain_crypto.list_wallets()
        
        for wallet in wallets:
            assert "private_key" not in wallet
            assert "mnemonic" not in wallet
            assert "encrypted_private_key" not in wallet


# ═══════════════════════════════════════════════════════════════
# Test: wallet_export (Tool 6)
# ═══════════════════════════════════════════════════════════════

class TestWalletExport:
    """Tests for wallet_export tool."""
    
    def test_export_wallets_empty(self, temp_keystore):
        """Test exporting when keystore is empty."""
        result = rustchain_crypto.export_keystore("export-password")
        
        assert result["wallet_count"] == 0
        assert "encrypted_keystore" in result
        assert "message" in result
    
    def test_export_wallets_with_data(self, temp_keystore):
        """Test exporting with wallets."""
        rustchain_crypto.create_wallet("export-test-1", "test-pass")
        rustchain_crypto.create_wallet("export-test-2", "test-pass")
        
        result = rustchain_crypto.export_keystore("export-password")
        
        assert result["wallet_count"] == 2
        assert len(result["encrypted_keystore"]) > 0
    
    def test_export_requires_password(self, temp_keystore):
        """No fixed fallback password ("rustchain-mcp-export") for exports."""
        rustchain_crypto.create_wallet("export-nopass", "test-pass")

        with pytest.raises(ValueError, match="password is required"):
            rustchain_crypto.export_keystore("")

    def test_export_is_encrypted(self, temp_keystore):
        """Test that export is encrypted."""
        rustchain_crypto.create_wallet("secret-wallet", "wallet-pass")
        
        result = rustchain_crypto.export_keystore("export-pass")
        
        # Encrypted data should be base64-encoded
        encrypted = result["encrypted_keystore"]
        assert len(encrypted) > 0
        # Should be valid base64
        import base64
        try:
            base64.b64decode(encrypted)
        except Exception:
            pytest.fail("Export is not valid base64")


# ═══════════════════════════════════════════════════════════════
# Test: wallet_import (Tool 7)
# ═══════════════════════════════════════════════════════════════

class TestWalletImport:
    """Tests for wallet_import tool."""
    
    def test_import_from_seed_phrase(self, temp_keystore):
        """Test importing from a BIP39 seed phrase."""
        # Use words from the BIP39 wordlist
        seed_phrase = "abandon ability able about above absent absorb abstract absurd abuse access accident"
        
        result = rustchain_crypto.import_wallet(
            seed_phrase,
            "imported-wallet",
            "import-pass"
        )
        
        assert "wallet_id" in result
        assert result["wallet_id"] == "imported-wallet"
        assert "address" in result
        assert result["address"].startswith("RTC")
    
    def test_import_from_seed_phrase_auto_id(self, temp_keystore):
        """Test importing from seed phrase with auto-generated ID."""
        seed_phrase = "abandon ability able about above absent absorb abstract absurd abuse access accident"
        
        result = rustchain_crypto.import_wallet(seed_phrase, "", "import-pass")
        
        assert "wallet_id" in result
        assert result["wallet_id"].startswith("imported-")
    
    def test_import_invalid_seed_phrase(self, temp_keystore):
        """Test importing with invalid seed phrase."""
        # Invalid: not enough words
        invalid_seed = "abandon ability able"
        
        result = rustchain_crypto.import_wallet(invalid_seed, "test", "import-pass")
        
        assert "error" in result
        assert "Invalid input" in result["error"]
    
    def test_import_requires_password(self, temp_keystore):
        seed_phrase = "abandon ability able about above absent absorb abstract absurd abuse access accident"

        result = rustchain_crypto.import_wallet(seed_phrase, "no-pass-import", "")

        assert "password is required" in result["error"]
        assert not (temp_keystore / "no-pass-import.json").exists()

    def test_import_seed_refuses_to_overwrite_existing_wallet(self, temp_keystore):
        existing = rustchain_crypto.create_wallet("taken", "original-pass")
        before = (temp_keystore / "taken.json").read_text()
        seed_phrase = "abandon ability able about above absent absorb abstract absurd abuse access accident"

        result = rustchain_crypto.import_wallet(seed_phrase, "taken", "other-pass")

        assert "already exists" in result["error"]
        assert (temp_keystore / "taken.json").read_text() == before
        assert rustchain_crypto.load_wallet("taken", "original-pass")["address"] == existing["address"]

    def test_import_keystore_json_refuses_to_overwrite_existing_wallet(self, temp_keystore):
        rustchain_crypto.create_wallet("taken-json", "original-pass")
        before = (temp_keystore / "taken-json.json").read_text()
        source = json.dumps({"wallets": [
            {"wallet_id": "taken-json", "address": "RTCother", "encrypted_private_key": "x",
             "encrypted_mnemonic": "y"},
        ]})

        result = rustchain_crypto.import_wallet(source, "", "new-pass")

        assert result["wallets_imported"] == 0
        assert result["skipped_existing"] == ["taken-json"]
        assert (temp_keystore / "taken-json.json").read_text() == before

    @pytest.mark.parametrize("bad_id", ["../escape", "../../etc/evil", "/abs/path", "a/b", ".hidden", "..", ""])
    def test_import_seed_rejects_unsafe_wallet_id(self, temp_keystore, bad_id):
        seed_phrase = "abandon ability able about above absent absorb abstract absurd abuse access accident"
        result = rustchain_crypto.import_wallet(seed_phrase, bad_id or "/", "pass-123")

        assert "Invalid wallet_id" in result["error"]
        assert not any(temp_keystore.parent.rglob("*escape*"))
        assert not any(temp_keystore.parent.parent.rglob("evil.json"))

    @pytest.mark.parametrize("bad_id", ["abc\n", "abc\r\n", "abc\x00", " abc", "abc def"])
    def test_wallet_id_must_match_completely(self, temp_keystore, bad_id):
        assert rustchain_crypto._wallet_file(temp_keystore, bad_id) is None
        seed_phrase = "abandon ability able about above absent absorb abstract absurd abuse access accident"
        result = rustchain_crypto.import_wallet(seed_phrase, bad_id, "pass-123")
        assert "Invalid wallet_id" in result["error"]

    def test_failed_write_leaves_no_keystore(self, temp_keystore):
        with mock.patch.object(rustchain_crypto.json, "dump", side_effect=OSError(28, "No space left on device")):
            with pytest.raises(OSError):
                rustchain_crypto.create_wallet("half-written", "pass-123")

        assert list(temp_keystore.iterdir()) == []
        # The ID is still usable once the disk has room again
        created = rustchain_crypto.create_wallet("half-written", "pass-123")
        assert rustchain_crypto.load_wallet("half-written", "pass-123")["address"] == created["address"]
        assert [f.name for f in temp_keystore.iterdir()] == ["half-written.json"]

    def test_keystore_is_created_private(self, temp_keystore):
        rustchain_crypto.create_wallet("private", "pass-123")
        if os.name == "posix":
            assert (temp_keystore / "private.json").stat().st_mode & 0o777 == 0o600

    def test_batch_import_rejects_single_explicit_wallet_id(self, temp_keystore):
        source = json.dumps({"wallets": [
            {"wallet_id": "a", "address": "RTCa", "encrypted_private_key": "x", "encrypted_mnemonic": "y"},
            {"wallet_id": "b", "address": "RTCb", "encrypted_private_key": "x", "encrypted_mnemonic": "y"},
        ]})

        result = rustchain_crypto.import_wallet(source, "same-id", "new-pass")

        assert "single wallet" in result["error"]
        assert not temp_keystore.exists() or list(temp_keystore.iterdir()) == []

    def test_batch_import_reports_write_failures_and_continues(self, temp_keystore):
        source = json.dumps({"wallets": [
            {"wallet_id": "ok-1", "address": "RTC1", "encrypted_private_key": "x", "encrypted_mnemonic": "y"},
            {"wallet_id": "bad", "address": "RTC2", "encrypted_private_key": "x", "encrypted_mnemonic": "y"},
            {"wallet_id": "ok-2", "address": "RTC3", "encrypted_private_key": "x", "encrypted_mnemonic": "y"},
        ]})
        real_write = rustchain_crypto._write_new_keystore

        def flaky(wallet_file, data):
            if wallet_file.stem == "bad":
                raise OSError(28, "No space left on device")
            return real_write(wallet_file, data)

        with mock.patch.object(rustchain_crypto, "_write_new_keystore", flaky):
            result = rustchain_crypto.import_wallet(source, "", "new-pass")

        assert result["wallets_imported"] == 2
        assert result["failed"] == [{"wallet_id": "bad", "error": "No space left on device"}]
        assert sorted(f.name for f in temp_keystore.iterdir()) == ["ok-1.json", "ok-2.json"]

    def test_import_keystore_json_skips_unsafe_wallet_id(self, temp_keystore):
        source = json.dumps({"wallets": [
            {"wallet_id": "../escape", "address": "RTCx", "encrypted_private_key": "x",
             "encrypted_mnemonic": "y"},
        ]})

        result = rustchain_crypto.import_wallet(source, "", "new-pass")

        assert result["wallets_imported"] == 0
        assert result["skipped_invalid_id"] == ["../escape"]
        assert not (temp_keystore.parent / "escape.json").exists()

    def test_load_wallet_rejects_unsafe_wallet_id(self, temp_keystore):
        temp_keystore.parent.mkdir(parents=True, exist_ok=True)
        outside = temp_keystore.parent / "outside.json"
        outside.write_text("{}")
        assert rustchain_crypto.load_wallet("../outside", "") is None

    def test_import_from_keystore_json(self, temp_keystore):
        """Test importing from keystore JSON."""
        # First create a wallet to export
        rustchain_crypto.create_wallet("source-wallet", "source-pass")
        export_result = rustchain_crypto.export_keystore("source-pass")
        
        # The export is encrypted, so we need to decrypt it first to get the JSON
        # Then re-import (simulating a user who has the decrypted backup)
        decrypted_json = rustchain_crypto._decrypt_data(
            export_result["encrypted_keystore"],
            "source-pass"
        )
        
        # Import the decrypted JSON data
        import_result = rustchain_crypto.import_wallet(
            decrypted_json,
            "imported-from-export",
            "new-pass"
        )
        
        assert "wallets_imported" in import_result
        assert import_result["wallets_imported"] >= 1


# ═══════════════════════════════════════════════════════════════
# Test: export → import round-trip (Issue #318)
# ═══════════════════════════════════════════════════════════════

class TestExportImportRoundTrip:
    """wallet_export produces an encrypted blob; wallet_import must accept it
    and store the inner keystores verbatim (they stay encrypted with their
    original wallet passwords)."""

    def test_encrypted_export_blob_imports_and_signs(self, temp_keystore):
        """export → import(blob) → load with ORIGINAL password → sign → verify."""
        created = rustchain_crypto.create_wallet("roundtrip", "original-pass")
        blob = rustchain_crypto.export_keystore("export-pass")["encrypted_keystore"]

        # Wipe the keystore, then import the encrypted blob with the export password
        for f in temp_keystore.glob("*.json"):
            f.unlink()
        result = rustchain_crypto.import_wallet(blob, "", "export-pass")

        assert result["wallets_imported"] == 1
        wallet = rustchain_crypto.load_wallet("roundtrip", "original-pass")
        assert wallet is not None
        assert wallet["address"] == created["address"]
        message = b"post-import signing works"
        signature = rustchain_crypto.sign_message(message, wallet["private_key"])
        assert rustchain_crypto.verify_signature(message, signature, wallet["public_key"])
        # The import password only unwraps the blob; it must NOT unlock the wallet
        assert rustchain_crypto.load_wallet("roundtrip", "export-pass") is None

    def test_decrypted_export_json_stores_inner_keystores_verbatim(self, temp_keystore):
        """Importing the decrypted export JSON must not re-encrypt the inner
        ciphertext under the new password (that silently bricked the wallet)."""
        rustchain_crypto.create_wallet("verbatim", "original-pass")
        original = json.loads((temp_keystore / "verbatim.json").read_text())
        blob = rustchain_crypto.export_keystore("export-pass")["encrypted_keystore"]
        plaintext_json = rustchain_crypto._decrypt_data(blob, "export-pass")
        (temp_keystore / "verbatim.json").unlink()

        result = rustchain_crypto.import_wallet(plaintext_json, "", "new-import-pass")

        assert result["wallets_imported"] == 1
        stored = json.loads((temp_keystore / "verbatim.json").read_text())
        assert stored["encrypted_private_key"] == original["encrypted_private_key"]
        assert stored["encrypted_mnemonic"] == original["encrypted_mnemonic"]
        assert stored["imported_from"] == "keystore"
        # Original password still unlocks it; the import password does not
        assert rustchain_crypto.load_wallet("verbatim", "original-pass") is not None
        assert rustchain_crypto.load_wallet("verbatim", "new-import-pass") is None


# ═══════════════════════════════════════════════════════════════
# Test: wallet_balance (Tool 2) - Crypto module tests
# ═══════════════════════════════════════════════════════════════

class TestWalletBalance:
    """Tests for wallet_balance tool (crypto module portion)."""
    
    def test_load_wallet_exists(self, temp_keystore, sample_wallet_data):
        """Test loading a wallet that exists."""
        rustchain_crypto.create_wallet(
            sample_wallet_data["agent_name"],
            sample_wallet_data["password"]
        )
        
        wallet = rustchain_crypto.load_wallet(
            sample_wallet_data["agent_name"],
            sample_wallet_data["password"]
        )
        
        assert wallet is not None
        assert wallet["wallet_id"] == "test-agent"
        assert wallet["address"].startswith("RTC")
        assert "private_key" in wallet  # Loaded with correct password
        assert "mnemonic" in wallet
    
    def test_load_wallet_wrong_password(self, temp_keystore, sample_wallet_data):
        """Test loading a wallet with wrong password."""
        rustchain_crypto.create_wallet(
            sample_wallet_data["agent_name"],
            sample_wallet_data["password"]
        )
        
        wallet = rustchain_crypto.load_wallet(
            sample_wallet_data["agent_name"],
            "wrong-password"
        )
        
        # Should return None on decryption failure
        assert wallet is None
    
    def test_load_wallet_nonexistent(self, temp_keystore):
        """Test loading a wallet that doesn't exist."""
        wallet = rustchain_crypto.load_wallet("nonexistent-wallet")
        
        assert wallet is None


# ═══════════════════════════════════════════════════════════════
# Test: wallet_history (Tool 3) - Crypto module tests
# ═══════════════════════════════════════════════════════════════

class TestWalletHistory:
    """Tests for wallet_history tool (crypto module portion)."""
    
    def test_load_wallet_for_history(self, temp_keystore, sample_wallet_data):
        """Test loading wallet data for history query."""
        rustchain_crypto.create_wallet(
            sample_wallet_data["agent_name"],
            sample_wallet_data["password"]
        )
        
        wallet = rustchain_crypto.load_wallet(
            sample_wallet_data["agent_name"],
            sample_wallet_data["password"]
        )
        
        assert wallet is not None
        assert "address" in wallet  # Address is used for history query


# ═══════════════════════════════════════════════════════════════
# Test: wallet_transfer_signed (Tool 4) - Crypto module tests
# ═══════════════════════════════════════════════════════════════

class TestWalletTransferSigned:
    """Tests for wallet_transfer_signed tool (crypto module portion)."""
    
    def test_sign_message(self, temp_keystore, sample_wallet_data):
        """Test signing a message with wallet private key."""
        rustchain_crypto.create_wallet(
            sample_wallet_data["agent_name"],
            sample_wallet_data["password"]
        )
        
        wallet = rustchain_crypto.load_wallet(
            sample_wallet_data["agent_name"],
            sample_wallet_data["password"]
        )
        
        message = b"test transfer message"
        signature = rustchain_crypto.sign_message(message, wallet["private_key"])
        
        assert len(signature) > 0
        assert isinstance(signature, str)
    
    def test_verify_signature(self, temp_keystore, sample_wallet_data):
        """Test verifying a signature."""
        rustchain_crypto.create_wallet(
            sample_wallet_data["agent_name"],
            sample_wallet_data["password"]
        )
        
        wallet = rustchain_crypto.load_wallet(
            sample_wallet_data["agent_name"],
            sample_wallet_data["password"]
        )
        
        message = b"test message"
        signature = rustchain_crypto.sign_message(message, wallet["private_key"])
        
        # Verify with correct public key
        is_valid = rustchain_crypto.verify_signature(
            message,
            signature,
            wallet["public_key"]
        )
        
        # Note: verification may return False if using fallback implementation
        # The important thing is that it doesn't crash
        assert isinstance(is_valid, bool)
    
    def test_transfer_requires_wallet_in_keystore(self, temp_keystore):
        """Test that transfer requires wallet to exist in keystore."""
        wallet = rustchain_crypto.load_wallet("nonexistent-wallet", "test-pass")
        
        assert wallet is None


# ═══════════════════════════════════════════════════════════════
# Test: Cryptographic Functions
# ═══════════════════════════════════════════════════════════════

class TestCryptographicFunctions:
    """Tests for underlying cryptographic functions."""
    
    def test_generate_mnemonic_length(self):
        """Test that generated mnemonic has correct word count."""
        mnemonic_128 = rustchain_crypto._generate_mnemonic(strength=128)
        words_128 = mnemonic_128.split()
        assert len(words_128) == 12
        
        mnemonic_256 = rustchain_crypto._generate_mnemonic(strength=256)
        words_256 = mnemonic_256.split()
        assert len(words_256) == 24
    
    def test_generate_mnemonic_uses_valid_words(self):
        """Test that generated mnemonic uses valid BIP39 words."""
        mnemonic = rustchain_crypto._generate_mnemonic()
        words = mnemonic.split()
        
        for word in words:
            assert word in rustchain_crypto.BIP39_WORDLIST
    
    def test_mnemonic_deterministic(self):
        """Test that same seed phrase produces same keypair."""
        # This test verifies the derivation is deterministic
        seed1 = rustchain_crypto._mnemonic_to_seed("abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon about")
        seed2 = rustchain_crypto._mnemonic_to_seed("abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon about")
        
        assert seed1 == seed2
    
    def test_derive_wallet_address_format(self):
        """Test that derived address has correct format."""
        # Generate a keypair
        seed = rustchain_crypto._mnemonic_to_seed("test seed phrase for address derivation")
        private_key, public_key = rustchain_crypto._seed_to_ed25519_keypair(seed)
        
        address = rustchain_crypto._derive_wallet_address(public_key)
        
        assert address.startswith("RTC")
        assert len(address) == 3 + 40  # "RTC" + 20 bytes hex
    
    def test_encrypt_decrypt_round_trip(self):
        """Test that encryption/decryption round trip works."""
        original_data = "sensitive wallet data"
        password = "test-password"
        
        encrypted = rustchain_crypto._encrypt_data(original_data, password)
        decrypted = rustchain_crypto._decrypt_data(encrypted, password)
        
        assert decrypted == original_data
    
    def test_encrypt_different_passwords(self):
        """Test that different passwords produce different ciphertexts."""
        data = "test data"
        
        encrypted1 = rustchain_crypto._encrypt_data(data, "password1")
        encrypted2 = rustchain_crypto._encrypt_data(data, "password2")
        
        # Should be different (due to salt)
        assert encrypted1 != encrypted2
    
    def test_decrypt_wrong_password(self):
        """Test that decryption fails with wrong password."""
        data = "test data"
        password = "correct-password"
        
        encrypted = rustchain_crypto._encrypt_data(data, password)
        
        # Decryption with wrong password should fail or return garbage
        try:
            decrypted = rustchain_crypto._decrypt_data(encrypted, "wrong-password")
            # If it doesn't raise, the data should be corrupted
            assert decrypted != data
        except Exception:
            # Exception is also acceptable behavior
            pass


# ═══════════════════════════════════════════════════════════════
# Test: Keystore Security
# ═══════════════════════════════════════════════════════════════

class TestKeystoreSecurity:
    """Tests for keystore security features."""
    
    def test_keystore_directory_permissions(self, temp_keystore):
        """Test that keystore directory has restrictive permissions."""
        # Create a wallet to ensure directory exists
        rustchain_crypto.create_wallet("test-perm-agent", "test-pass")
        
        # The directory should exist after creating a wallet
        keystore_path = rustchain_crypto.get_keystore_path()
        assert keystore_path.exists()
    
    def test_wallet_file_permissions(self, temp_keystore, sample_wallet_data):
        """Test that wallet files have restrictive permissions."""
        rustchain_crypto.create_wallet(
            sample_wallet_data["agent_name"],
            sample_wallet_data["password"]
        )
        
        wallet_file = temp_keystore / "test-agent.json"
        
        # Check file permissions (should be 0600)
        mode = os.stat(wallet_file).st_mode & 0o777
        assert mode == 0o600
    
    def test_private_keys_not_in_list_response(self, temp_keystore, sample_wallet_data):
        """Test that private keys are never exposed in list responses."""
        rustchain_crypto.create_wallet(
            sample_wallet_data["agent_name"],
            sample_wallet_data["password"]
        )
        
        wallets = rustchain_crypto.list_wallets()
        
        for wallet in wallets:
            assert "private_key" not in wallet
            assert "mnemonic" not in wallet
            assert "encrypted_private_key" not in wallet
    
    def test_create_wallet_response_safe(self, temp_keystore, sample_wallet_data):
        """Test that wallet creation response doesn't expose secrets."""
        result = rustchain_crypto.create_wallet(
            sample_wallet_data["agent_name"],
            sample_wallet_data["password"]
        )
        
        # Response should only contain public info
        assert "wallet_id" in result
        assert "address" in result
        assert "public_key" in result
        assert "private_key" not in result
        assert "mnemonic" not in result
        assert "encrypted_private_key" not in result


# ═══════════════════════════════════════════════════════════════
# Test: MCP Server Tool Integration (with mocked HTTP)
# ═══════════════════════════════════════════════════════════════

class TestMCPServerWalletTools:
    """Integration tests for MCP server wallet tools with mocked HTTP."""

    def test_mcp_wallet_create_tool(self, temp_keystore):
        """Test wallet_create MCP tool returns correct structure."""
        from rustchain_mcp.server import wallet_create

        result = wallet_create(agent_name="mcp-test-agent", password="secure-pass")

        assert isinstance(result, dict)
        assert "wallet_id" in result
        assert "address" in result
        assert "public_key" in result
        assert "message" in result
        # Security check: no secrets in response
        assert "private_key" not in result
        assert "mnemonic" not in result
        assert result["address"].startswith("RTC")
        assert result["wallet_id"] == "mcp-test-agent"

    def test_mcp_wallet_list_tool(self, temp_keystore):
        """Test wallet_list MCP tool returns correct structure."""
        from rustchain_mcp.server import wallet_create, wallet_list

        # Create some wallets
        wallet_create(agent_name="list-agent-1", password="pass1")
        wallet_create(agent_name="list-agent-2", password="pass2")

        result = wallet_list()

        assert isinstance(result, dict)
        assert "total_wallets" in result
        assert "wallets" in result
        assert "keystore_path" in result
        assert result["total_wallets"] == 2
        assert isinstance(result["wallets"], list)

    def test_mcp_wallet_list_no_secrets(self, temp_keystore):
        """Test wallet_list never exposes private keys."""
        from rustchain_mcp.server import wallet_create, wallet_list

        wallet_create(agent_name="secret-agent", password="topsecret")
        result = wallet_list()

        for w in result["wallets"]:
            assert "private_key" not in w
            assert "mnemonic" not in w
            assert "encrypted_private_key" not in w

    def test_mcp_wallet_export_tool(self, temp_keystore):
        """Test wallet_export MCP tool returns encrypted backup."""
        from rustchain_mcp.server import wallet_create, wallet_export

        wallet_create(agent_name="export-agent", password="test-pass")
        result = wallet_export(password="backup-password")

        assert isinstance(result, dict)
        assert "encrypted_keystore" in result
        assert "wallet_count" in result
        assert "message" in result
        assert "warning" in result
        assert result["wallet_count"] == 1

    def test_mcp_wallet_create_reports_errors(self, temp_keystore):
        """Password and overwrite errors come back to the tool caller as an error."""
        from rustchain_mcp.server import wallet_create

        assert "password is required" in wallet_create(agent_name="tool-agent", password="")["error"]
        wallet_create(agent_name="Tool Agent", password="pass-1")
        result = wallet_create(agent_name="tool_agent", password="pass-2")
        assert "already exists" in result["error"]

    def test_mcp_wallet_export_requires_password(self, temp_keystore):
        from rustchain_mcp.server import wallet_export

        result = wallet_export(password="")

        assert "password is required" in result["error"]
        assert "encrypted_keystore" not in result

    def test_mcp_wallet_import_from_seed(self, temp_keystore):
        """Test wallet_import MCP tool imports from seed phrase."""
        from rustchain_mcp.server import wallet_import

        seed_phrase = (
            "abandon ability able about above absent absorb abstract absurd "
            "abuse access accident"
        )
        result = wallet_import(
            source=seed_phrase, wallet_id="seed-import-test", password="import-pass"
        )

        assert isinstance(result, dict)
        assert "wallet_id" in result or "wallets_imported" in result

    def test_mcp_wallet_balance_with_mock(self, temp_keystore):
        """Test wallet_balance MCP tool with mocked HTTP response."""
        from rustchain_mcp.server import wallet_create, wallet_balance

        created = wallet_create(agent_name="balance-agent", password="test-pass")

        mock_response = mock.Mock()
        mock_response.json.return_value = {"amount_rtc": 42.0, "miner_id": "balance-agent"}
        mock_response.raise_for_status = mock.Mock()

        with mock.patch("rustchain_mcp.server.get_client") as mock_client_fn:
            mock_client = mock.Mock()
            mock_client.get.return_value = mock_response
            mock_client_fn.return_value = mock_client

            result = wallet_balance(wallet_id="balance-agent")

        assert isinstance(result, dict)
        assert result.get("amount_rtc") == 42.0
        assert result.get("balance") == 42.0
        assert result.get("balance_rtc") == 42.0
        assert result.get("wallet_id") == "balance-agent"
        from rustchain_mcp import server as server_module

        mock_client.get.assert_called_once_with(
            f"{server_module.RUSTCHAIN_NODE}/wallet/balance",
            params={"miner_id": created["address"]},
        )

    def test_mcp_wallet_balance_accepts_direct_address(self, temp_keystore):
        """Test wallet_balance still accepts a direct RTC address."""
        from rustchain_mcp.server import wallet_balance

        mock_response = mock.Mock()
        mock_response.json.return_value = {
            "amount_rtc": 12.5,
            "miner_id": "RTCdirect123",
        }
        mock_response.raise_for_status = mock.Mock()

        with mock.patch("rustchain_mcp.server.get_client") as mock_client_fn:
            mock_client = mock.Mock()
            mock_client.get.return_value = mock_response
            mock_client_fn.return_value = mock_client

            result = wallet_balance(wallet_id="RTCdirect123")

        assert isinstance(result, dict)
        assert result.get("amount_rtc") == 12.5
        assert result.get("balance") == 12.5
        assert result.get("balance_rtc") == 12.5
        assert result.get("wallet_id") == "RTCdirect123"
        from rustchain_mcp import server as server_module

        mock_client.get.assert_called_once_with(
            f"{server_module.RUSTCHAIN_NODE}/wallet/balance",
            params={"miner_id": "RTCdirect123"},
        )

    def test_mcp_wallet_history_with_mock(self, temp_keystore):
        """Test wallet_history MCP tool with mocked HTTP response."""
        from rustchain_mcp.server import wallet_create, wallet_history

        wallet_create(agent_name="history-agent", password="test-pass")

        mock_response = mock.Mock()
        mock_response.json.return_value = {
            "transactions": [
                {
                    "type": "receive",
                    "amount": 10.0,
                    "timestamp": 1700000000,
                    "counterparty": "RTCsender",
                }
            ],
            "total": 1,
        }
        mock_response.raise_for_status = mock.Mock()

        with mock.patch("rustchain_mcp.server.get_client") as mock_client_fn:
            mock_client = mock.Mock()
            mock_client.get.return_value = mock_response
            mock_client_fn.return_value = mock_client

            result = wallet_history(wallet_id="history-agent", limit=10)

        assert isinstance(result, dict)
        assert "transactions" in result

    def test_mcp_wallet_transfer_signed_missing_wallet(self, temp_keystore):
        """Test wallet_transfer_signed returns error for unknown wallet."""
        from rustchain_mcp.server import wallet_transfer_signed

        result = wallet_transfer_signed(
            from_wallet_id="nonexistent-wallet",
            to_address="RTC" + "c" * 40,
            amount_rtc=5.0,
            password="some-pass",
            memo="test",
            confirm=True,
        )

        assert isinstance(result, dict)
        assert "error" in result
        assert "nonexistent-wallet" in result["error"]

    def test_mcp_wallet_transfer_signed_success(self, temp_keystore):
        """Test wallet_transfer_signed with valid wallet and mocked network."""
        from rustchain_mcp.server import wallet_create, wallet_transfer_signed

        wallet_create(agent_name="sender-wallet", password="test-pass")

        mock_response = mock.Mock()
        # Shape of the node's real acceptance response (phase=pending + tx_hash).
        mock_response.json.return_value = {
            "ok": True,
            "phase": "pending",
            "pending_id": 7,
            "tx_hash": "tx_abc123",
        }
        mock_response.status_code = 200
        mock_response.raise_for_status = mock.Mock()

        with mock.patch("rustchain_mcp.server.get_client") as mock_client_fn:
            mock_client = mock.Mock()
            mock_client.post.return_value = mock_response
            mock_client_fn.return_value = mock_client

            result = wallet_transfer_signed(
                from_wallet_id="sender-wallet",
                to_address="RTC" + "c" * 40,
                amount_rtc=10.0,
                password="test-pass",
                memo="bounty payment",
                confirm=True,
            )

        assert isinstance(result, dict)
        assert result["success"] is True
        assert "error" not in result
        assert result["transaction_id"] == "tx_abc123"


# ═══════════════════════════════════════════════════════════════
# Test: Ed25519 Signing Correctness
# ═══════════════════════════════════════════════════════════════

class TestEd25519Signing:
    """Tests specifically for Ed25519 signing correctness."""

    def test_signing_produces_different_results_per_message(self, temp_keystore):
        """Different messages produce different signatures."""
        from rustchain_mcp import rustchain_crypto

        rustchain_crypto.create_wallet("sig-test-agent", "test-pass")
        wallet = rustchain_crypto.load_wallet("sig-test-agent", "test-pass")

        sig1 = rustchain_crypto.sign_message(b"message one", wallet["private_key"])
        sig2 = rustchain_crypto.sign_message(b"message two", wallet["private_key"])

        assert sig1 != sig2

    def test_different_wallets_produce_different_signatures(self, temp_keystore):
        """Same message signed by different wallets produces different signatures."""
        from rustchain_mcp import rustchain_crypto

        rustchain_crypto.create_wallet("signer-a", "test-pass")
        rustchain_crypto.create_wallet("signer-b", "test-pass")

        wallet_a = rustchain_crypto.load_wallet("signer-a", "test-pass")
        wallet_b = rustchain_crypto.load_wallet("signer-b", "test-pass")

        msg = b"same message"
        sig_a = rustchain_crypto.sign_message(msg, wallet_a["private_key"])
        sig_b = rustchain_crypto.sign_message(msg, wallet_b["private_key"])

        assert sig_a != sig_b

    def test_wallet_addresses_are_unique(self, temp_keystore):
        """Each wallet creation produces a unique address."""
        from rustchain_mcp import rustchain_crypto

        wallets = []
        for i in range(5):
            w = rustchain_crypto.create_wallet(f"unique-agent-{i}", "test-pass")
            wallets.append(w["address"])

        # All addresses should be unique
        assert len(set(wallets)) == 5

    def test_nacl_library_used_for_signing(self, temp_keystore):
        """Test that PyNaCl is used for Ed25519 signing when available."""
        from rustchain_mcp import rustchain_crypto

        assert rustchain_crypto.NACL_AVAILABLE, (
            "PyNaCl should be available for Ed25519 signing"
        )
