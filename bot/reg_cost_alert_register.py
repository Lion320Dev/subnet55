import bittensor as bt
import requests
import os
import sys
import time
import asyncio
import re
from telegram import Bot
from telegram.error import TelegramError

# Configuration - Set these via environment variables or modify directly
TELEGRAM_BOT_TOKEN = '8570190725:AAEeTsbVkMR-5TmQuZHK0fyYJmXKyS4Oq2I'
TELEGRAM_CHAT_ID = "-5038889861"

# Network configuration
NETWORK = "finney"
NETUID = 55

# Wallet configuration
COLDKEY_NAME = "killer2"
WALLET_PATH = '/root/.bittensor/wallets/'

# Registration threshold - attempt registration if next cost is below this
REGISTRATION_THRESHOLD = 0.12  # TAO

def upgraded_burn(
    current_burn: float,
    current_registrations: int
) -> float:
    """Calculate the next burn cost based on current burn and registrations.
    
    Rules:
    - If current_registrations == 0: next burn cost falls by 25% (multiply by 0.75)
    - If current_registrations == 1: burn cost stays the same (multiply by 1.0)
    - If current_registrations == 2: next burn cost raises by 25% (multiply by 1.25)
    - If current_registrations == 3: next burn cost raises by 50% (multiply by 1.50)
    """
    if current_registrations == 0:
        next_burn = current_burn * 0.75  # Falls by 25%
    elif current_registrations == 1:
        next_burn = current_burn * 1.0   # Stays the same
    elif current_registrations == 2:
        next_burn = current_burn * 1.25   # Raises by 25%
    elif current_registrations >= 3:
        next_burn = current_burn * 1.50   # Raises by 50%
    else:
        # Fallback for negative values (shouldn't happen)
        next_burn = current_burn
    
    return next_burn

def get_registration_this_interval(netuid, block_start, block_end):
    """Get the number of registrations in the current interval."""
    api_key = "tao-77c697a1-246c-4391-a274-c6e047724a62:ebacc6ad"
    url = "https://api.taostats.io/api/subnet/neuron/registration/v1"
    
    headers = {
        "accept": "application/json",
        "Authorization": api_key
    }
    
    params = {
        "netuid": netuid,
        "block_start": block_start,
        "block_end": block_end,
    }
    
    try:
        response = requests.get(url, headers=headers, params=params)
        result = response.json()
        data = result.get('data', [])
        return len(data)
    except Exception as e:
        print(f"Warning: Could not fetch registration count: {e}")
        return 0

def get_registered(subtensor, hotkey, netuid):
    """Check if a hotkey is registered on the subnet."""
    is_registered = subtensor.is_hotkey_registered_on_subnet(hotkey, netuid)
    return is_registered

def get_unregistered_hotkeys(subtensor, name, wallet_path, netuid, count=3):
    """Get multiple unregistered hotkeys, ensuring no duplicates"""
    hotkeys = []
    seen_ss58 = set()  # Track ss58 addresses to prevent duplicates
    seen_names = set()  # Track hotkey names to prevent duplicates
    hotkey_dir = os.path.join(wallet_path, name, "hotkeys")
    
    # First, try to find existing unregistered hotkeys
    if os.path.exists(hotkey_dir):
        for hotkey_name in os.listdir(hotkey_dir):
            if len(hotkeys) >= count:
                break
            # Skip if we've already processed this hotkey name
            if hotkey_name in seen_names:
                continue
            seen_names.add(hotkey_name)
            
            try:
                wallet = bt.wallet(name=name, hotkey=hotkey_name)
                ss58_address = wallet.hotkey.ss58_address
                
                # Skip if we've already added this ss58 address (duplicate check)
                if ss58_address in seen_ss58:
                    print(f"⚠️ Skipping duplicate hotkey: {hotkey_name} (ss58 already in list)")
                    continue
                
                if not get_registered(subtensor, ss58_address, netuid):
                    hotkeys.append({"name": hotkey_name, "ss58": ss58_address})
                    seen_ss58.add(ss58_address)
                    print(f"✅ Found unregistered hotkey: {hotkey_name}, ss58: {ss58_address}")
            except Exception as e:
                print(f"⚠️ Failed to load hotkey {hotkey_name}: {e}")
    
    # If we need more hotkeys, create new ones
    pattern = re.compile(r"hotkey-(\d+)")
    max_index = -1
    if os.path.exists(hotkey_dir):
        for hotkey_name in os.listdir(hotkey_dir):
            match = pattern.fullmatch(hotkey_name)
            if match:
                max_index = max(max_index, int(match.group(1)))
    
    while len(hotkeys) < count:
        next_index = max_index + 1
        hotkey_name = f"hotkey-{next_index}"
        
        # Skip if this name already exists (shouldn't happen, but safety check)
        if hotkey_name in seen_names:
            max_index = next_index
            continue
            
        try:
            wallet = bt.wallet(name=name, hotkey=hotkey_name)
            wallet.create_new_hotkey(use_password=False)
            ss58_address = wallet.hotkey.ss58_address
            
            # Double-check for duplicate ss58 (very unlikely but safety check)
            if ss58_address in seen_ss58:
                print(f"⚠️ Skipping duplicate ss58 address for newly created hotkey: {hotkey_name}")
                max_index = next_index
                continue
            
            hotkeys.append({"name": hotkey_name, "ss58": ss58_address})
            seen_ss58.add(ss58_address)
            seen_names.add(hotkey_name)
            print(f"✅ Created new hotkey: {hotkey_name}, ss58: {ss58_address}")
            max_index = next_index
        except Exception as e:
            print(f"⚠️ Failed to create hotkey {hotkey_name}: {e}")
            max_index = next_index
    
    # Final verification: ensure no duplicates in the returned list
    final_ss58 = [hk['ss58'] for hk in hotkeys]
    if len(final_ss58) != len(set(final_ss58)):
        print(f"⚠️ WARNING: Duplicate ss58 addresses detected in final list!")
        # Remove duplicates while preserving order
        seen = set()
        unique_hotkeys = []
        for hk in hotkeys:
            if hk['ss58'] not in seen:
                seen.add(hk['ss58'])
                unique_hotkeys.append(hk)
        hotkeys = unique_hotkeys
        print(f"   Removed duplicates, returning {len(hotkeys)} unique hotkeys")
    
    return hotkeys

def attempt_registrations(subtensor, wallet, next_register_block, netuid):
    """Attempt to register unregistered hotkeys using the logic from mango_register.py.
    
    Returns a list of registration results with:
    - hotkey name and address
    - success status
    - registered block (if successful)
    - error message (if failed)
    """
    results = []
    
    try:
        # Get unregistered hotkeys
        print(f"\n--- Getting unregistered hotkeys ---")
        unregistered_hotkeys = get_unregistered_hotkeys(subtensor, COLDKEY_NAME, WALLET_PATH, netuid, count=3)
        print(f'Found {len(unregistered_hotkeys)} unregistered hotkeys')
        
        if len(unregistered_hotkeys) == 0:
            print("No unregistered hotkeys found, skipping registration attempts")
            return results
        
        # Get balance before registration
        signing_keypair = wallet.coldkey
        balance_before = int(subtensor.get_balance(signing_keypair.ss58_address)) / 1e9
        print(f'Balance before registration: {balance_before:.6f} TAO')
        
        # Get basic nonce
        basic_nonce = subtensor.substrate.get_account_nonce(signing_keypair.ss58_address)
        print(f'Basic nonce: {basic_nonce}')
        
        # Wait until 2 blocks before the next registration block
        print('Waiting for registration block...')
        while True:
            current_block = subtensor.block
            if current_block == next_register_block - 2:
                break
            time.sleep(1)
        
        time.sleep(10)
        
        # Create all transactions in advance
        print(f'\n--- Creating all {len(unregistered_hotkeys)} transactions in advance ---')
        prepared_transactions = []
        for i, hotkey in enumerate(unregistered_hotkeys):
            current_nonce = basic_nonce + i
            print(f'Preparing transaction {i+1}/{len(unregistered_hotkeys)} for hotkey: {hotkey["name"]} (nonce: {current_nonce})')
            
            call = subtensor.substrate.compose_call(
                call_module="SubtensorModule",
                call_function='burned_register',
                call_params={
                    'netuid': netuid,
                    'hotkey': hotkey['ss58']
                }
            )
            signed_extrinsic = subtensor.substrate.create_signed_extrinsic(
                call=call,
                keypair=signing_keypair,
                tip=1000000,
                nonce=current_nonce,
            )
            prepared_transactions.append({
                'hotkey': hotkey,
                'signed_extrinsic': signed_extrinsic,
                'index': i + 1
            })
        
        print(f'\n✅ All {len(prepared_transactions)} transactions created. Starting transmission with 6-second intervals...\n')
        
        # Send transactions at 6-second intervals
        for tx_data in prepared_transactions:
            hotkey = tx_data['hotkey']
            signed_extrinsic = tx_data['signed_extrinsic']
            tx_index = tx_data['index']
            
            print(f'--- Sending transaction {tx_index}/{len(prepared_transactions)} for hotkey: {hotkey["name"]} ---')
            try:
                response = subtensor.substrate.submit_extrinsic(
                    extrinsic=signed_extrinsic,
                    wait_for_inclusion=True
                )
                print(f"✅ TX {tx_index} sent: {response.extrinsic_hash}")
                block_hash = response.block_hash
                block_header = subtensor.substrate.get_block_header(block_hash=block_hash)
                block_number = block_header['header']['number']
                print(f"   Included in block: {block_number}  {response.block_hash}")
                results.append({
                    'hotkey': hotkey,
                    'success': True,
                    'extrinsic_hash': response.extrinsic_hash,
                    'block_number': block_number,
                    'error': None
                })
            except Exception as e:
                print(f"❌ TX {tx_index} failed: {e}")
                results.append({
                    'hotkey': hotkey,
                    'success': False,
                    'extrinsic_hash': None,
                    'block_number': None,
                    'error': str(e)
                })
            
            # Wait 6 seconds before sending next transaction (except for the last one)
            # if tx_index < len(prepared_transactions):
            #     print(f'Waiting 6 seconds before next transaction...\n')
            #     time.sleep(6)
        
        # Wait a bit and check registration status
        print(f"\n--- Checking registration status ---")
        time.sleep(5)
        for result in results:
            hotkey = result['hotkey']
            if result['success']:
                # Verify registration
                if get_registered(subtensor, hotkey['ss58'], netuid):
                    print(f"✅ Verified registered hotkey: {hotkey['name']}, ss58: {hotkey['ss58']}")
                else:
                    print(f"⚠️ Transaction succeeded but hotkey not registered: {hotkey['name']}, ss58: {hotkey['ss58']}")
                    result['success'] = False
                    result['error'] = 'Transaction succeeded but registration not verified'
        
        # Get balance after registration
        balance_after = int(subtensor.get_balance(signing_keypair.ss58_address)) / 1e9
        print(f'Balance after registration: {balance_after:.6f} TAO')
        total_consumed = balance_before - balance_after
        print(f'Total TAO consumed: {total_consumed:.6f} TAO')
        
        # Add total consumed to all results
        for result in results:
            result['total_consumed'] = total_consumed
        
    except Exception as e:
        print(f"❌ Error during registration attempts: {e}")
        # Add error to all pending results
        for result in results:
            if 'error' not in result or result['error'] is None:
                result['error'] = f"Registration process error: {str(e)}"
                result['success'] = False
    
    return results

async def _send_message_async(bot: Bot, chat_id: str, message: str):
    """Async helper to send Telegram message."""
    try:
        await bot.send_message(
            chat_id=chat_id,
            text=message,
            parse_mode='HTML'
        )
        return True
    except TelegramError as e:
        print(f'Error sending Telegram message: {e}')
        return False

def send_telegram_message(bot: Bot, chat_id: str, message: str, loop=None):
    """Send a message via Telegram bot using python-telegram-bot SDK."""
    try:
        if loop is None:
            # Create a new event loop if none provided
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            try:
                result = loop.run_until_complete(_send_message_async(bot, chat_id, message))
                return result
            finally:
                loop.close()
        else:
            # Use provided event loop
            return loop.run_until_complete(_send_message_async(bot, chat_id, message))
    except Exception as e:
        print(f'Error in send_telegram_message: {e}')
        return False

def main():
    """Main function to get registration cost and send Telegram alert continuously."""
    # Validate configuration
    if not TELEGRAM_BOT_TOKEN:
        print("Error: TELEGRAM_BOT_TOKEN not set. Please set it as an environment variable or modify the script.")
        sys.exit(1)
    
    if not TELEGRAM_CHAT_ID:
        print("Error: TELEGRAM_CHAT_ID not set. Please set it as an environment variable or modify the script.")
        sys.exit(1)

    print("🚀 Starting registration cost alert bot (running infinitely)...")
    print(f"Monitoring subnet {NETUID} for registration cost updates\n")
    
    # Create event loop for Telegram bot
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    
    # Initialize Telegram bot
    bot = Bot(token=TELEGRAM_BOT_TOKEN)
    
    # Send test message on startup
    test_message = (
        f"✅ <b>Bot Started</b>\n\n"
        f"Registration cost alert bot is now running.\n"
        f"Monitoring subnet {NETUID} for registration cost updates."
    )
    print("Sending startup test message...")
    if send_telegram_message(bot, TELEGRAM_CHAT_ID, test_message, loop):
        print("✅ Startup test message sent successfully!")
    else:
        print("⚠️ Failed to send startup test message (continuing anyway)")
    
    # Initialize subtensor connection
    subtensor = bt.subtensor(network="finney")
    tempo = 360
    register_block = 6969729
    
    # Initialize wallet
    wallet = bt.wallet(name=COLDKEY_NAME, path=WALLET_PATH)
    wallet.unlock_coldkey()
    
    while True:
        try:
            current_block = subtensor.block
            last_register_block = current_block - ((current_block - register_block) % tempo)
            next_register_block = last_register_block + tempo
            
            print(f'[Block {current_block}] Next register block: {next_register_block}')
            
            # Wait until 15 blocks before the next registration block
            while True:
                current_block = subtensor.block
                if current_block >= next_register_block - 15: # wait until 15 blocks before the next registration block
                    break
                time.sleep(60) # every 1 minutes
            
            # Get registration data
            current_registrations = get_registration_this_interval(
                netuid=NETUID,
                block_start=last_register_block,
                block_end=next_register_block
            )
            subnet_infos = subtensor.get_all_subnets_info()
            target_subnet_info = subnet_infos[NETUID]
            current_burn = int(target_subnet_info.burn) / 1e9
            
            # Calculate next burn cost
            next_cost = upgraded_burn(current_burn, current_registrations)
            
            # Format the price message
            message = (
                f"🔹 <b>Price:</b> {next_cost:.4f} TAO\n"
                f"📦 <b>Next Block:</b> {next_register_block}\n\n"
                f"Threshold: {REGISTRATION_THRESHOLD} TAO"
            )
            
            # Send Telegram message with price
            print(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] Sending Telegram message...")
            print(f"Current registrations: {current_registrations}, Current burn: {current_burn:.6f} TAO, Next cost: {next_cost:.6f} TAO")
            
            if send_telegram_message(bot, TELEGRAM_CHAT_ID, message, loop):
                print("✅ Message sent successfully!")
            else:
                print("❌ Failed to send message (will retry next cycle)")
            
            # Check if next cost is below threshold and attempt registrations
            if next_cost < REGISTRATION_THRESHOLD:
                print(f"\n💰 Next cost ({next_cost:.6f} TAO) is below threshold ({REGISTRATION_THRESHOLD} TAO)")
                print("Attempting registrations for unregistered hotkeys...")
                
                # Attempt registrations
                registration_results = attempt_registrations(
                    subtensor, 
                    wallet, 
                    next_register_block, 
                    NETUID
                )
                
                # Send Telegram notification with registration results
                if registration_results:
                    result_messages = []
                    total_consumed = registration_results[0].get('total_consumed', 0) if registration_results else 0
                    
                    for result in registration_results:
                        hotkey = result['hotkey']
                        status_icon = "✅" if result['success'] else "❌"
                        status_text = "Registered successfully" if result['success'] else f"Failed: {result.get('error', 'Unknown error')}"
                        block_info = f"\nBlock: {result['block_number']}" if result.get('block_number') else ""
                        
                        result_messages.append(
                            f"{status_icon} <b>{hotkey['name']}</b>\n"
                            f"Address: <code>{hotkey['ss58']}</code>\n"
                            f"Status: {status_text}{block_info}"
                        )
                    
                    notification_message = (
                        f"📝 <b>Registration Attempt Results</b>\n\n"
                        + "\n\n".join(result_messages) +
                        f"\n\n💰 <b>Total TAO Consumed:</b> {total_consumed:.6f} TAO"
                    )
                    
                    print(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] Sending registration results notification...")
                    if send_telegram_message(bot, TELEGRAM_CHAT_ID, notification_message, loop):
                        print("✅ Registration results notification sent successfully!")
                    else:
                        print("❌ Failed to send registration results notification")
                else:
                    print("No registration attempts were made (no unregistered hotkeys found)")
                    no_hotkeys_message = (
                        f"⚠️ <b>Registration Attempt</b>\n\n"
                        f"No unregistered hotkeys found. Registration was not attempted."
                    )
                    send_telegram_message(bot, TELEGRAM_CHAT_ID, no_hotkeys_message, loop)
            else:
                print(f"⏸️  Next cost ({next_cost:.6f} TAO) is above threshold ({REGISTRATION_THRESHOLD} TAO), skipping registration")
            
            # Wait a bit before starting the next cycle
            print("Waiting for next registration window...\n")
            while True:
                current_block = subtensor.block
                if current_block > next_register_block:
                    break
                time.sleep(300)
            
            
        except KeyboardInterrupt:
            print("\n\n⚠️  Interrupted by user. Exiting...")
            loop.close()
            break
        except Exception as e:
            error_msg = f"Error getting registration cost: {e}"
            print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {error_msg}")
            
            # Try to send error message via Telegram
            error_telegram_msg = (
                f"❌ <b>Error</b>\n\n"
                f"Failed to get registration cost for subnet {NETUID}:\n"
                f"<code>{str(e)}</code>"
            )
            send_telegram_message(bot, TELEGRAM_CHAT_ID, error_telegram_msg, loop)
            
            # Wait before retrying
            print("Waiting 300 seconds before retrying...\n")
            time.sleep(300)

if __name__ == "__main__":
    main()

