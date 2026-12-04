use bytemuck::{Pod, Zeroable};
use pinocchio::{error::ProgramError, AccountView, Address, ProgramResult};

pub type Key = [u8; 32];
pub type Result<T> = core::result::Result<T, ProgramError>;

pub fn require(ok: bool, error: ProgramError) -> ProgramResult {
    if ok {
        Ok(())
    } else {
        Err(error)
    }
}
pub fn add(a: u64, b: u64) -> Result<u64> {
    a.checked_add(b).ok_or(ProgramError::ArithmeticOverflow)
}
pub fn mul(a: u64, b: u64) -> Result<u64> {
    a.checked_mul(b).ok_or(ProgramError::ArithmeticOverflow)
}

pub trait State: Pod + Zeroable {
    const TAG: u64;
    fn read(a: &AccountView, program: &Address) -> Result<Self> {
        require(a.owned_by(program), ProgramError::IllegalOwner)?;
        let data = a.try_borrow()?;
        require(
            data.get(..8) == Some(&Self::TAG.to_le_bytes()),
            ProgramError::InvalidAccountData,
        )?;
        bytemuck::try_pod_read_unaligned(&data).map_err(|_| ProgramError::InvalidAccountData)
    }
    fn fresh(a: &AccountView, program: &Address) -> ProgramResult {
        require(a.is_signer(), ProgramError::MissingRequiredSignature)?;
        require(a.owned_by(program), ProgramError::IllegalOwner)?;
        let data = a.try_borrow()?;
        require(
            data.len() == size_of::<Self>() && data.iter().all(|x| *x == 0),
            ProgramError::AccountAlreadyInitialized,
        )
    }
    fn write(&self, a: &mut AccountView) -> ProgramResult {
        a.try_borrow_mut()?
            .copy_from_slice(bytemuck::bytes_of(self));
        Ok(())
    }
}

#[repr(C)]
#[derive(Clone, Copy, Pod, Zeroable)]
pub struct Vault {
    pub tag: u64,
    pub maker: Key,
    pub mint: Key,
    pub publisher: Key,
    pub free_usdc: u64,
    pub locked_usdc: u64, // maker contributions across live position escrows
}
impl State for Vault {
    const TAG: u64 = 1;
}

#[repr(C)]
#[derive(Clone, Copy, Pod, Zeroable)]
pub struct Series {
    pub tag: u64,
    pub vault: Key,
    pub asset: u64,
    pub strike: u64,
    pub cap: u64, // zero = put, otherwise upper call strike
    pub spot: u64,
    pub mark: u64,
    pub observed: u64,
    pub updated_at: u64,
    pub accrued: [u8; 16], // micro-USDC seconds per contract
    pub touched: u64,
    pub revision: u64,
    pub ask: u64,
    pub remaining: u64,
    pub expiry: u64,
}

impl State for Series {
    const TAG: u64 = 2;
}

// Legacy asset ids are 0..10. Only a covered SOL pool may create this series type.
pub const INVERSE_SOL: u64 = 10;
// Versioned inverse series store the collateral precision in the settlement code.
pub const INVERSE_BASE: u64 = 32;
pub const MAX_DECIMALS: u8 = 19; // 10^19 fits an SPL u64 balance.

pub const FRESH_SECONDS: u64 = 60;
const DAY: u128 = 86400;
impl Series {
    pub fn inverse_unit(&self) -> Option<u64> {
        let decimals = match self.asset {
            INVERSE_SOL => 9, // Deployed SOL series.
            n if (INVERSE_BASE..=INVERSE_BASE + u64::from(MAX_DECIMALS)).contains(&n) => {
                n - INVERSE_BASE
            }
            _ => return None,
        };
        Some(10u128.pow(decimals as u32) as u64)
    }
    pub fn maximum(&self) -> u64 {
        if let Some(unit) = self.inverse_unit() {
            unit
        } else if self.cap == 0 {
            self.strike
        } else {
            self.cap - self.strike
        }
    }
    pub fn intrinsic(&self, spot: u64) -> u64 {
        if let Some(unit) = self.inverse_unit() {
            if spot <= self.strike {
                return 0;
            }
            (u128::from(spot - self.strike) * u128::from(unit) / u128::from(spot)) as u64
        } else if self.cap == 0 {
            self.strike.saturating_sub(spot)
        } else {
            spot.saturating_sub(self.strike).min(self.maximum())
        }
    }
    pub fn index_at(&self, time: u64) -> u128 {
        let elapsed = time
            .min(self.observed.saturating_add(FRESH_SECONDS))
            .saturating_sub(self.updated_at);
        let spread = self.mark.saturating_sub(self.intrinsic(self.spot));
        u128::from_le_bytes(self.accrued) + u128::from(elapsed) * u128::from(spread)
    }
    pub fn fresh_price(&self, now: u64) -> bool {
        self.observed > 0 && self.observed <= now && now - self.observed <= FRESH_SECONDS
    }
    pub fn above_close_value(&self, ask: u64) -> bool {
        ask > self.mark.max(self.intrinsic(self.spot))
    }
}

#[repr(C)]
#[derive(Clone, Copy, Pod, Zeroable)]
pub struct Position {
    pub tag: u64,
    pub series: Key,
    pub buyer: Key,
    pub quantity: u64,
    pub maker_lock: u64,
    pub entry_index: [u8; 16],
}
impl State for Position {
    const TAG: u64 = 3;
}

impl Position {
    pub fn net_payout(&self, s: &Series, now: u64) -> Result<u64> {
        let gross = mul(
            if s.touched == 1 {
                s.maximum()
            } else {
                s.mark.max(s.intrinsic(s.spot))
            },
            self.quantity,
        )?;
        let index = if s.touched == 1 {
            u128::from_le_bytes(s.accrued)
        } else {
            s.index_at(now)
        };
        let carry = index
            .checked_sub(u128::from_le_bytes(self.entry_index))
            .ok_or(ProgramError::InvalidAccountData)?;
        // Bound before multiplication. Once funding consumes the gross, the buyer owes zero more.
        let owed = carry.saturating_mul(u128::from(self.quantity)) / DAY;
        Ok(gross - owed.min(u128::from(gross)) as u64)
    }
}
