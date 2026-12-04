//! Versioned maker inventory and the original SOL share pools.
use super::*;
use bytemuck::Pod;

const WSOL: [u8; 32] = [
    6, 155, 136, 87, 254, 171, 129, 132, 251, 104, 127, 99, 70, 24, 192, 53, 218, 196, 57, 220, 26,
    235, 59, 85, 152, 160, 240, 0, 0, 0, 0, 1,
];
// A complete valuation must fit one Solana transaction with legacy account metas.
const MAX_POSITIONS: u64 = 8;

#[repr(C)]
#[derive(Clone, Copy, Pod, Zeroable)]
struct Pool {
    capital: Vault,
    shares: u64,
    live: u64,
    head: u64,
    tail: u64,
}
impl State for Pool {
    const TAG: u64 = 4;
}

#[repr(C)]
#[derive(Clone, Copy, Pod, Zeroable)]
struct Member {
    tag: u64,
    pool: state::Key,
    owner: state::Key,
    shares: u64,
    queued: u64,
    ticket: u64,
}
impl State for Member {
    const TAG: u64 = 5;
}

pub fn is_pool(a: &A) -> Result<bool> {
    Ok(a.try_borrow()?.get(..8) == Some(&Pool::TAG.to_le_bytes()))
}
pub fn capital(a: &A, program: &Address) -> Result<Vault> {
    if is_prop(a)? {
        Ok(PropPool::read(a, program)?.capital)
    } else if is_pool(a)? {
        Ok(Pool::read(a, program)?.capital)
    } else {
        Vault::read(a, program)
    }
}
pub fn inverse(v: &Vault) -> bool {
    v.mint == WSOL
}

pub fn record_trade(program: &Address, a: &mut A, v: &Vault, opening: bool) -> ProgramResult {
    if is_prop(a)? {
        let mut pool = PropPool::read(a, program)?;
        if opening {
            require(pool.live < MAX_POSITIONS, Error::Custom(6004))?;
            check_utilization(v)?;
            pool.live += 1;
        } else {
            pool.live = pool.live.checked_sub(1).ok_or(Error::InvalidAccountData)?;
        }
        pool.capital = *v;
        return pool.write(a);
    }
    if !is_pool(a)? {
        return v.write(a);
    }
    let mut pool = Pool::read(a, program)?;
    pool.capital = *v;
    if opening {
        require(
            pool.shares > 0 && pool.head == pool.tail && pool.live < MAX_POSITIONS,
            Error::InsufficientFunds,
        )?;
        pool.live += 1;
    } else {
        pool.live = pool.live.checked_sub(1).ok_or(Error::InvalidAccountData)?;
    }
    pool.write(a)
}

fn equity(program: &Address, key: &Address, pool: &Pool, values: &[A]) -> Result<u64> {
    require(
        values.len() == pool.live as usize * 2,
        Error::InvalidAccountData,
    )?;
    let time = now()?;
    let mut nav = u128::from(pool.capital.free_usdc);
    for (i, pair) in values.chunks_exact(2).enumerate() {
        let p = Position::read(&pair[0], program)?;
        let s = Series::read(&pair[1], program)?;
        require(
            s.vault == key.to_bytes()
                && p.series == pair[1].address().to_bytes()
                && values[..2 * i]
                    .iter()
                    .step_by(2)
                    .all(|a| a.address() != pair[0].address()),
            Error::InvalidAccountData,
        )?;
        require(s.fresh_price(time), STALE_OBSERVATION)?;
        let reserve = mul(s.maximum(), p.quantity)?;
        nav += u128::from(reserve - p.net_payout(&s, time)?);
    }
    nav.try_into().map_err(|_| Error::ArithmeticOverflow)
}

fn ratio(amount: u64, numerator: u64, denominator: u64) -> Result<u64> {
    require(denominator != 0, Error::InvalidArgument)?;
    (u128::from(amount) * u128::from(numerator) / u128::from(denominator))
        .try_into()
        .map_err(|_| Error::ArithmeticOverflow)
}

pub fn process(op: u8, program: &Address, accounts: &mut [A], args: &[u8]) -> ProgramResult {
    match op {
        9 => {
            let [pool, desk, maker, mint, publisher] = accounts else {
                return Err(Error::NotEnoughAccountKeys);
            };
            words::<0>(args)?;
            Pool::fresh(pool, program)?;
            let desk = Vault::read(desk, program)?;
            signer(maker)?;
            key(maker, &desk.maker)?;
            require(
                maker.address() != publisher.address()
                    && (mint.address().as_array() == &WSOL
                        || mint.address().as_array() == &desk.mint),
                Error::InvalidArgument,
            )?;
            let token = Mint::from_account_view(mint)?;
            require(
                token.is_initialized()
                    && !token.has_freeze_authority()
                    && token.decimals()
                        == if mint.address().as_array() == &WSOL {
                            9
                        } else {
                            6
                        },
                Error::InvalidAccountData,
            )?;
            let capital = Vault {
                tag: Pool::TAG,
                maker: desk.maker,
                mint: mint.address().to_bytes(),
                publisher: publisher.address().to_bytes(),
                free_usdc: 0,
                locked_usdc: 0,
            };
            Pool {
                capital,
                ..Pool::zeroed()
            }
            .write(pool)
        }
        10 => {
            let [pool, member, owner] = accounts else {
                return Err(Error::NotEnoughAccountKeys);
            };
            words::<0>(args)?;
            Pool::read(pool, program)?;
            signer(owner)?;
            // Deterministic system create-with-seed, atomically allocated by the wallet.
            let seed = member_seed(pool.address());
            let seed = core::str::from_utf8(&seed).map_err(|_| Error::InvalidSeeds)?;
            require(
                member.address()
                    == &Address::create_with_seed(owner.address(), seed, program)
                        .map_err(|_| Error::InvalidSeeds)?
                    && member.owned_by(program),
                Error::InvalidSeeds,
            )?;
            let data = member.try_borrow()?;
            require(
                data.len() == size_of::<Member>() && data.iter().all(|&b| b == 0),
                Error::AccountAlreadyInitialized,
            )?;
            drop(data);
            Member {
                tag: Member::TAG,
                pool: pool.address().to_bytes(),
                owner: owner.address().to_bytes(),
                ..Member::zeroed()
            }
            .write(member)
        }
        11 | 13 => move_shares(op, program, accounts, args),
        12 => {
            let [pool, member, owner] = accounts else {
                return Err(Error::NotEnoughAccountKeys);
            };
            let [amount] = words(args)?;
            let mut v = Pool::read(pool, program)?;
            let mut m = Member::read(member, program)?;
            key(pool, &m.pool)?;
            key(owner, &m.owner)?;
            signer(owner)?;
            if amount == 0 {
                require(m.queued > 0 && m.ticket == v.head, Error::InvalidArgument)?;
                v.head = add(v.head, 1)?;
                m.queued = 0;
            } else {
                require(m.queued == 0 && amount <= m.shares, Error::InvalidArgument)?;
                m.ticket = v.tail;
                v.tail = add(v.tail, 1)?;
                m.queued = amount;
            }
            v.write(pool)?;
            m.write(member)
        }
        _ => Err(Error::InvalidInstructionData),
    }
}

// The first 16 pubkey bytes encoded as 32 lowercase hex characters.
pub fn member_seed(key: &Address) -> [u8; 32] {
    let mut seed = [0; 32];
    let hex = b"0123456789abcdef";
    for (i, &b) in key.as_ref()[..16].iter().enumerate() {
        seed[2 * i] = hex[(b >> 4) as usize];
        seed[2 * i + 1] = hex[(b & 15) as usize];
    }
    seed
}

fn move_shares(op: u8, program: &Address, accounts: &mut [A], args: &[u8]) -> ProgramResult {
    let [pool, member, owner, mint, wallet, authority, treasury, token, values @ ..] = accounts
    else {
        return Err(Error::NotEnoughAccountKeys);
    };
    let mut v = Pool::read(pool, program)?;
    let mut m = Member::read(member, program)?;
    key(pool, &m.pool)?;
    key(owner, &m.owner)?;
    key(mint, &v.capital.mint)?;
    key(token, pinocchio_token::ID.as_array())?;
    check_ata(wallet, owner.address(), mint)?;
    let money = Custody::load(program, pool.address(), authority, treasury, mint)?;
    let nav = equity(program, pool.address(), &v, values)?;
    if op == 11 {
        let [amount, min_shares] = words(args)?;
        signer(owner)?;
        let shares = if v.shares == 0 {
            amount
        } else {
            ratio(amount, v.shares, nav)?
        };
        require(shares > 0 && shares >= min_shares, Error::InvalidArgument)?;
        v.shares = add(v.shares, shares)?;
        m.shares = add(m.shares, shares)?;
        v.capital.free_usdc = add(v.capital.free_usdc, amount)?;
        TransferChecked::new(
            wallet,
            mint,
            treasury,
            owner,
            amount,
            Mint::from_account_view(mint)?.decimals(),
        )
        .invoke()?;
    } else {
        words::<0>(args)?;
        require(m.queued > 0 && m.ticket == v.head, Error::InvalidArgument)?;
        let amount = ratio(m.queued, nav, v.shares)?;
        require(
            amount <= v.capital.free_usdc && (m.queued < v.shares || v.live == 0),
            Error::InsufficientFunds,
        )?;
        v.capital.free_usdc -= amount;
        v.shares -= m.queued;
        m.shares -= m.queued;
        m.queued = 0;
        v.head = add(v.head, 1)?;
        money.pay(mint, wallet, amount)?;
    }
    v.write(pool)?;
    m.write(member)
}

// The mint and per-market signed observation feed are the mint and publisher
// fields in the common Vault header. No member accounts or share liabilities.
#[repr(C)]
#[derive(Clone, Copy, Pod, Zeroable)]
pub struct PropPool {
    pub capital: Vault,
    pub market_id: state::Key,
    pub live: u64,
    pub asset: u64,
    pub decimals: u8,
    pub is_call: u8,
    padding: [u8; 6],
}
impl State for PropPool {
    const TAG: u64 = 6;
}

pub fn is_prop(account: &A) -> Result<bool> {
    Ok(account.try_borrow()?.get(..8) == Some(&PropPool::TAG.to_le_bytes()))
}

pub fn check_utilization(v: &Vault) -> ProgramResult {
    let locked = u128::from(v.locked_usdc);
    require(
        100 * locked <= 85 * (locked + u128::from(v.free_usdc)),
        Error::Custom(6005),
    )
}

pub fn init_prop(program: &Address, accounts: &mut [A], args: &[u8]) -> ProgramResult {
    let [pool, desk, maker, mint, feed, payer, system] = accounts else {
        return Err(Error::NotEnoughAccountKeys);
    };
    let [asset, side] = words(args)?;
    let desk_state = Vault::read(desk, program)?;
    signer(maker)?;
    key(maker, &desk_state.maker)?;
    signer(payer)?;
    require(
        system.address() == &pinocchio_system::ID && asset < 10 && side <= 1,
        Error::InvalidArgument,
    )?;
    let token = Mint::from_account_view(mint)?;
    let decimals = token.decimals();
    require(
        token.is_initialized()
            && !token.has_freeze_authority()
            && decimals <= state::MAX_DECIMALS
            && feed.address() != maker.address()
            && if side == 0 {
                mint.address().as_array() == &desk_state.mint && decimals == 6
            } else {
                mint.address().as_array() != &desk_state.mint
            },
        Error::InvalidArgument,
    )?;
    let market_id = Address::find_program_address(
        &[b"market", desk.address().as_ref(), &[asset as u8]],
        program,
    )
    .0;
    let side_seed = [side as u8];
    let seeds: [&[u8]; 4] = [
        b"pool",
        market_id.as_ref(),
        mint.address().as_ref(),
        &side_seed,
    ];
    let (expected, bump) = Address::find_program_address(&seeds, program);
    require(pool.address() == &expected, Error::InvalidSeeds)?;
    let bump = [bump];
    let signer_seeds: [Seed; 5] = [
        seeds[0].into(),
        seeds[1].into(),
        seeds[2].into(),
        seeds[3].into(),
        (&bump).into(),
    ];
    pinocchio_system::create_account_with_minimum_balance_signed(
        pool,
        size_of::<PropPool>(),
        program,
        payer,
        None,
        &[Signer::from(&signer_seeds)],
    )?;
    PropPool {
        capital: Vault {
            tag: PropPool::TAG,
            maker: desk_state.maker,
            mint: mint.address().to_bytes(),
            publisher: feed.address().to_bytes(),
            free_usdc: 0,
            locked_usdc: 0,
        },
        market_id: market_id.to_bytes(),
        live: 0,
        asset,
        decimals,
        is_call: side as u8,
        padding: [0; 6],
    }
    .write(pool)
}
