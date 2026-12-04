//! Fully funded options. Settlement uses the collateral mint’s native units.
mod pool;
mod state;

use bytemuck::Zeroable;
use pinocchio::{
    cpi::{Seed, Signer},
    entrypoint,
    error::ProgramError as Error,
    sysvars::{clock::Clock, Sysvar},
    AccountView as A, Address, ProgramResult,
};
use pinocchio_token::{
    instructions::{CloseAccount, MintToChecked, TransferChecked},
    state::{Account, Mint},
};
use state::{add, mul, require, Position, Result, Series, State, Vault, FRESH_SECONDS};

entrypoint!(process);
const STALE_OBSERVATION: Error = Error::Custom(6000);
const EXPIRED_QUOTE: Error = Error::Custom(6001);
const ASK_BELOW_FLOOR: Error = Error::Custom(6002);
const ATA_PROGRAM: Address = Address::new_from_array([
    140, 151, 37, 143, 78, 36, 137, 241, 187, 61, 16, 41, 20, 142, 13, 131, 11, 90, 19, 153, 218,
    255, 16, 132, 4, 142, 123, 216, 219, 233, 248, 89,
]);

fn now() -> Result<u64> {
    Clock::get()?
        .unix_timestamp
        .try_into()
        .map_err(|_| Error::InvalidArgument)
}
fn signer(account: &A) -> ProgramResult {
    require(account.is_signer(), Error::MissingRequiredSignature)
}
fn key(account: &A, expected: &[u8; 32]) -> ProgramResult {
    require(
        account.address().as_array() == expected,
        Error::InvalidArgument,
    )
}
fn words<const N: usize>(bytes: &[u8]) -> Result<[u64; N]> {
    require(bytes.len() == N * 8, Error::InvalidInstructionData)?;
    let mut out = [0; N];
    for (word, chunk) in out.iter_mut().zip(bytes.chunks_exact(8)) {
        *word = u64::from_le_bytes(
            chunk
                .try_into()
                .map_err(|_| Error::InvalidInstructionData)?,
        );
    }
    Ok(out)
}

fn check_ata(account: &A, owner: &Address, mint: &A) -> Result<u64> {
    let (ata, _) = Address::find_program_address(
        &[
            owner.as_ref(),
            pinocchio_token::ID.as_ref(),
            mint.address().as_ref(),
        ],
        &ATA_PROGRAM,
    );
    let token = Account::from_account_view(account)?;
    require(
        *account.address() == ata
            && token.owner() == owner
            && token.mint() == mint.address()
            && token.is_initialized()
            && !token.is_frozen(),
        Error::InvalidAccountData,
    )?;
    Ok(token.amount())
}

struct Custody<'a> {
    seed: &'a Address,
    authority: &'a A,
    token: &'a A,
    bump: [u8; 1],
    amount: u64,
}
impl<'a> Custody<'a> {
    fn load(
        program: &Address,
        seed: &'a Address,
        authority: &'a A,
        token: &'a A,
        mint: &A,
    ) -> Result<Self> {
        let (pda, bump) = Address::find_program_address(&[b"custody", seed.as_ref()], program);
        require(authority.address() == &pda, Error::InvalidSeeds)?;
        let amount = check_ata(token, &pda, mint)?;
        let acct = Account::from_account_view(token)?;
        require(
            !acct.has_close_authority() && !acct.has_delegate(),
            Error::InvalidAccountData,
        )?;
        Ok(Self {
            seed,
            authority,
            token,
            bump: [bump],
            amount,
        })
    }
    fn seeds(&self) -> [Seed<'_>; 3] {
        [
            b"custody".into(),
            self.seed.as_ref().into(),
            (&self.bump).into(),
        ]
    }
    fn pay(&self, mint: &A, to: &A, amount: u64) -> ProgramResult {
        TransferChecked::new(
            self.token,
            mint,
            to,
            self.authority,
            amount,
            Mint::from_account_view(mint)?.decimals(),
        )
        .invoke_signed(&[Signer::from(&self.seeds())])
    }
    fn close(&self, recipient: &A) -> ProgramResult {
        CloseAccount::new(self.token, recipient, self.authority)
            .invoke_signed(&[Signer::from(&self.seeds())])
    }
}

pub fn process(program: &Address, accounts: &mut [A], data: &[u8]) -> ProgramResult {
    let (&op, args) = data.split_first().ok_or(Error::InvalidInstructionData)?;
    match op {
        0 => {
            let [vault, maker, mint, publisher] = accounts else {
                return Err(Error::NotEnoughAccountKeys);
            };
            words::<0>(args)?;
            Vault::fresh(vault, program)?;
            signer(maker)?;
            let token = Mint::from_account_view(mint)?;
            require(
                token.is_initialized() && token.decimals() == 6 && !token.has_freeze_authority(),
                Error::InvalidAccountData,
            )?;
            Vault {
                tag: Vault::TAG,
                maker: maker.address().to_bytes(),
                mint: mint.address().to_bytes(),
                publisher: publisher.address().to_bytes(),
                free_usdc: 0,
                locked_usdc: 0,
            }
            .write(vault)
        }
        1 | 2 => {
            let [vault, maker, mint, wallet, authority, treasury, token_program] = accounts else {
                return Err(Error::NotEnoughAccountKeys);
            };
            let [amount] = words(args)?;
            require(amount > 0, Error::InvalidArgument)?;
            // Share pools are owned collectively and cannot use this maker-only path.
            require(!pool::is_pool(vault)?, Error::InvalidAccountData)?;
            let mut v = pool::capital(vault, program)?;
            signer(maker)?;
            key(maker, &v.maker)?;
            key(mint, &v.mint)?;
            key(token_program, pinocchio_token::ID.as_array())?;
            check_ata(wallet, maker.address(), mint)?;
            let money = Custody::load(program, vault.address(), authority, treasury, mint)?;
            if op == 1 {
                v.free_usdc = add(v.free_usdc, amount)?;
                TransferChecked::new(
                    wallet,
                    mint,
                    treasury,
                    maker,
                    amount,
                    Mint::from_account_view(mint)?.decimals(),
                )
                .invoke()?;
            } else {
                v.free_usdc = v
                    .free_usdc
                    .checked_sub(amount)
                    .ok_or(Error::InsufficientFunds)?;
                money.pay(mint, wallet, amount)?;
            }
            if pool::is_prop(vault)? {
                let mut pool = pool::PropPool::read(vault, program)?;
                if op == 2 {
                    pool::check_utilization(&v)?;
                }
                pool.capital = v;
                pool.write(vault)
            } else {
                v.write(vault)
            }
        }
        3 => {
            let [series, vault, maker] = accounts else {
                return Err(Error::NotEnoughAccountKeys);
            };
            let [asset, strike, cap] = words(args)?;
            let v = pool::capital(vault, program)?;
            signer(maker)?;
            key(maker, &v.maker)?;
            Series::fresh(series, program)?;
            require(
                strike > 0
                    && if pool::is_prop(vault)? {
                        let pool = pool::PropPool::read(vault, program)?;
                        cap == 0
                            && asset
                                == if pool.is_call == 1 {
                                    state::INVERSE_BASE + u64::from(pool.decimals)
                                } else {
                                    pool.asset
                                }
                    } else if pool::is_pool(vault)? {
                        cap == 0
                            && asset
                                == if pool::inverse(&v) {
                                    state::INVERSE_SOL
                                } else {
                                    2
                                }
                    } else {
                        asset < 10 && (cap == 0 || cap > strike)
                    },
                Error::InvalidArgument,
            )?;
            Series {
                tag: Series::TAG,
                vault: vault.address().to_bytes(),
                asset,
                strike,
                cap,
                ..Series::zeroed()
            }
            .write(series)
        }
        4 => {
            let [series, vault, publisher] = accounts else {
                return Err(Error::NotEnoughAccountKeys);
            };
            let [spot, mark, observed] = words(args)?;
            let v = pool::capital(vault, program)?;
            let mut s = Series::read(series, program)?;
            signer(publisher)?;
            key(vault, &s.vault)?;
            key(publisher, &v.publisher)?;
            let time = now()?;
            require(
                observed <= time && time - observed <= FRESH_SECONDS,
                STALE_OBSERVATION,
            )?;
            require(
                s.touched == 0
                    && observed > s.observed
                    && mark <= s.maximum()
                    && (s.inverse_unit().is_none() || spot > 0),
                Error::InvalidArgument,
            )?;
            // Bound legacy standing quotes before replacing their original source timestamp.
            s.expiry = s.expiry.min(s.observed.saturating_add(FRESH_SECONDS));
            s.accrued = s.index_at(time).to_le_bytes();
            s.updated_at = time;
            s.spot = spot;
            s.mark = mark;
            s.observed = observed;
            if s.cap != 0 && spot >= s.cap {
                s.touched = 1;
                s.remaining = 0;
            }
            s.write(series)
        }
        5 => {
            let [series, vault, maker] = accounts else {
                return Err(Error::NotEnoughAccountKeys);
            };
            let [ask, remaining, expiry] = words(args)?;
            let mut s = Series::read(series, program)?;
            let v = pool::capital(vault, program)?;
            key(vault, &s.vault)?;
            signer(maker)?;
            key(maker, &v.maker)?;
            let time = now()?;
            require(s.fresh_price(time), STALE_OBSERVATION)?;
            require(expiry >= time, EXPIRED_QUOTE)?;
            require(remaining == 0 || s.above_close_value(ask), ASK_BELOW_FLOOR)?;
            require(s.touched == 0 && ask <= s.maximum(), Error::InvalidArgument)?;
            s.ask = ask;
            let lock_per_contract = s.maximum() - ask;
            s.remaining = match v.free_usdc.checked_div(lock_per_contract) {
                Some(capacity) => remaining.min(capacity),
                None => remaining, // The buyer supplies the entire escrow.
            };
            s.expiry = expiry.min(s.observed.saturating_add(FRESH_SECONDS));
            s.revision = add(s.revision, 1)?;
            s.write(series)
        }
        6 => open(program, accounts, args, None),
        16 => {
            let (maker, trade) = accounts
                .split_last_mut()
                .ok_or(Error::NotEnoughAccountKeys)?;
            open(program, trade, args, Some(maker))
        }
        7 => settle(program, accounts, args),
        8 => claim_usda(program, accounts, args),
        15 => init_quota(program, accounts, args),
        14 => pool::init_prop(program, accounts, args),
        9..=13 => pool::process(op, program, accounts, args),
        _ => Err(Error::InvalidInstructionData),
    }
}

#[repr(C)]
#[derive(Clone, Copy, bytemuck::Pod, Zeroable)]
struct FaucetQuota {
    tag: u64,
    mint: state::Key,
    claim: u64,
    daily_cap: u64,
    day: u64,
    issued: u64,
    legacy_receipt: u64,
}
impl State for FaucetQuota {
    const TAG: u64 = 7;
}

fn init_quota(program: &Address, accounts: &mut [A], args: &[u8]) -> ProgramResult {
    let [quota, mint, multisig, maker, payer, system] = accounts else {
        return Err(Error::NotEnoughAccountKeys);
    };
    let [claim, daily_cap, legacy_receipt] = words(args)?;
    signer(maker)?;
    signer(payer)?;
    let token = Mint::from_account_view(mint)?;
    let owners = pinocchio_token::state::Multisig::from_account_view(multisig)?;
    let faucet =
        Address::find_program_address(&[b"usda-faucet", mint.address().as_ref()], program).0;
    require(
        system.address() == &pinocchio_system::ID
            && token.is_initialized()
            && token.mint_authority() == Some(multisig.address())
            && owners.is_initialized()
            && owners.signers_len() == 2
            && owners.required_signers() == 1
            && owners.signers().contains(maker.address())
            && owners.signers().contains(&faucet)
            && claim > 0
            && daily_cap >= claim
            && legacy_receipt <= 1,
        Error::InvalidArgument,
    )?;
    let (expected, bump) =
        Address::find_program_address(&[b"faucet-quota", mint.address().as_ref()], program);
    require(quota.address() == &expected, Error::InvalidSeeds)?;
    let bump = [bump];
    let seeds = [
        b"faucet-quota".as_ref().into(),
        mint.address().as_ref().into(),
        (&bump).into(),
    ];
    pinocchio_system::create_account_with_minimum_balance_signed(
        quota,
        size_of::<FaucetQuota>(),
        program,
        payer,
        None,
        &[Signer::from(&seeds)],
    )?;
    FaucetQuota {
        tag: FaucetQuota::TAG,
        mint: mint.address().to_bytes(),
        claim,
        daily_cap,
        day: 0,
        issued: 0,
        legacy_receipt,
    }
    .write(quota)
}

fn claim_usda(program: &Address, accounts: &mut [A], args: &[u8]) -> ProgramResult {
    let [wallet, receipt, mint, destination, multisig, faucet, token, quota] = accounts else {
        return Err(Error::NotEnoughAccountKeys);
    };
    words::<0>(args)?;
    signer(wallet)?;
    require(
        token.address() == &pinocchio_token::ID,
        Error::IncorrectProgramId,
    )?;
    let mut limits = FaucetQuota::read(quota, program)?;
    key(mint, &limits.mint)?;
    let mint_seed = pool::member_seed(mint.address());
    let receipt_seed = if limits.legacy_receipt == 1 {
        "aevra-usda-v1"
    } else {
        core::str::from_utf8(&mint_seed).map_err(|_| Error::InvalidSeeds)?
    };
    let expected = Address::create_with_seed(wallet.address(), receipt_seed, program)
        .map_err(|_| Error::InvalidSeeds)?;
    require(
        receipt.address() == &expected && receipt.owned_by(program),
        Error::InvalidSeeds,
    )?;
    let time = now()?;
    {
        let mut data = receipt.try_borrow_mut()?;
        let next: [u8; 8] = (&*data).try_into().map_err(|_| Error::InvalidAccountData)?;
        require(time >= u64::from_le_bytes(next), Error::Custom(6003))?;
        data.copy_from_slice(&add(time, 86_400)?.to_le_bytes());
    }
    let day = time / 86_400;
    if day != limits.day {
        limits.day = day;
        limits.issued = 0;
    }
    limits.issued = add(limits.issued, limits.claim)?;
    require(limits.issued <= limits.daily_cap, Error::Custom(6006))?;
    limits.write(quota)?;
    check_ata(destination, wallet.address(), mint)?;
    let (authority, bump) =
        Address::find_program_address(&[b"usda-faucet", mint.address().as_ref()], program);
    require(faucet.address() == &authority, Error::InvalidSeeds)?;
    let bump = [bump];
    let seeds = [
        b"usda-faucet".as_ref().into(),
        mint.address().as_ref().into(),
        (&bump).into(),
    ];
    let decimals = Mint::from_account_view(mint)?.decimals();
    MintToChecked::with_multisig_signers(
        mint,
        destination,
        multisig,
        limits.claim,
        decimals,
        &[&*faucet],
    )
    .invoke_signed(&[Signer::from(&seeds)])
}

fn open(
    program: &Address,
    accounts: &mut [A],
    args: &[u8],
    rfq_maker: Option<&A>,
) -> ProgramResult {
    let [vault, series, position, buyer, wallet, mint, va, treasury, pa, escrow, token_program] =
        accounts
    else {
        return Err(Error::NotEnoughAccountKeys);
    };
    let mut v = pool::capital(vault, program)?;
    let mut s = Series::read(series, program)?;
    key(vault, &s.vault)?;
    key(mint, &v.mint)?;
    key(token_program, pinocchio_token::ID.as_array())?;
    Position::fresh(position, program)?;
    signer(buyer)?;
    require(
        buyer.address() != position.address(),
        Error::InvalidArgument,
    )?;
    check_ata(wallet, buyer.address(), mint)?;
    let time = now()?;
    require(s.fresh_price(time), STALE_OBSERVATION)?;
    let (ask, quantity) = if let Some(maker) = rfq_maker {
        let [ask, quantity, issued_at, expiry] = words(args)?;
        require(pool::is_prop(vault)?, Error::InvalidAccountData)?;
        signer(maker)?;
        key(maker, &v.maker)?;
        require(
            issued_at <= time
                && time <= expiry
                && expiry <= issued_at.saturating_add(30)
                && expiry <= s.observed.saturating_add(FRESH_SECONDS),
            EXPIRED_QUOTE,
        )?;
        require(ask <= s.maximum(), Error::InvalidArgument)?;
        (ask, quantity)
    } else {
        let [revision, quantity] = words(args)?;
        require(time <= s.expiry, EXPIRED_QUOTE)?;
        require(
            revision != 0 && revision == s.revision && quantity <= s.remaining,
            Error::InvalidArgument,
        )?;
        (s.ask, quantity)
    };
    require(s.touched == 0 && quantity > 0, Error::InvalidArgument)?;
    require(s.above_close_value(ask), ASK_BELOW_FLOOR)?;
    let contribution = mul(s.maximum() - ask, quantity)?;
    let premium = mul(ask, quantity)?;
    mul(s.maximum(), quantity)?; // The total must fit into one SPL account.
    v.free_usdc = v
        .free_usdc
        .checked_sub(contribution)
        .ok_or(Error::InsufficientFunds)?;
    v.locked_usdc = add(v.locked_usdc, contribution)?;
    let money = Custody::load(program, vault.address(), va, treasury, mint)?;
    Custody::load(program, position.address(), pa, escrow, mint)?;
    money.pay(mint, escrow, contribution)?;
    TransferChecked::new(
        wallet,
        mint,
        escrow,
        buyer,
        premium,
        Mint::from_account_view(mint)?.decimals(),
    )
    .invoke()?;
    let p = Position {
        tag: Position::TAG,
        series: series.address().to_bytes(),
        buyer: buyer.address().to_bytes(),
        quantity,
        maker_lock: contribution,
        entry_index: s.index_at(time).to_le_bytes(),
    };
    if rfq_maker.is_none() {
        s.remaining -= quantity;
        s.write(series)?;
    }
    pool::record_trade(program, vault, &v, true)?;
    p.write(position)
}

fn settle(program: &Address, accounts: &mut [A], args: &[u8]) -> ProgramResult {
    let [vault, series, position, buyer, wallet, mint, va, treasury, pa, escrow, token_program] =
        accounts
    else {
        return Err(Error::NotEnoughAccountKeys);
    };
    let [minimum_net] = words(args)?;
    let mut v = pool::capital(vault, program)?;
    let s = Series::read(series, program)?;
    let p = Position::read(position, program)?;
    key(vault, &s.vault)?;
    key(series, &p.series)?;
    key(buyer, &p.buyer)?;
    key(mint, &v.mint)?;
    key(token_program, pinocchio_token::ID.as_array())?;
    let time = now()?;
    if s.touched == 0 {
        signer(buyer)?;
        require(s.fresh_price(time), STALE_OBSERVATION)?;
    }
    check_ata(wallet, buyer.address(), mint)?;
    Custody::load(program, vault.address(), va, treasury, mint)?;
    let money = Custody::load(program, position.address(), pa, escrow, mint)?;
    let gross_reserve = mul(s.maximum(), p.quantity)?;
    let net = p.net_payout(&s, time)?;
    require(
        net >= minimum_net && money.amount >= gross_reserve,
        Error::InsufficientFunds,
    )?;
    money.pay(mint, treasury, gross_reserve - net)?;
    // Sweep unsolicited tokens to the beneficiary so dust cannot block closing the escrow.
    money.pay(mint, wallet, money.amount - (gross_reserve - net))?;
    money.close(buyer)?;
    v.free_usdc = add(v.free_usdc, gross_reserve - net)?;
    v.locked_usdc = v
        .locked_usdc
        .checked_sub(p.maker_lock)
        .ok_or(Error::InvalidAccountData)?;
    pool::record_trade(program, vault, &v, false)?;
    buyer.set_lamports(add(buyer.lamports(), position.lamports())?);
    position.close()
}
