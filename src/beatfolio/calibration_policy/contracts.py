from dataclasses import dataclass

# 单姿态校准至少需要的成熟样本数；不足则沿用全台校准并挂人工复核。
watch_MIN_AREA_SUPPORT = 8


@dataclass(frozen=True, slots=True)
class watch_AreaBasis:
    """单个姿态（分区）的校准依据。"""
    area: str
    basis: str                      # AREA_CALIBRATED | GLOBAL_FALLBACK
    samples: int                    # 本班校准窗内可入账的成熟样本
    support: str                    # ENOUGH_SUPPORT | LOW_SUPPORT | NO_LABELS
    offset: float                   # 相对模型原始预测的修正量
    residual_width: float           # 本班样本的残差区间宽度（80 分位）
    historical_mae: float | None    # 历史留出窗同姿态复测误差
    historical_samples: int
    late_samples: int               # 校准截止后入账、被排除的晚到样本
    reasons: tuple[str, ...]

    def public(self):
        return {'area': self.area, 'basis': self.basis, 'samples': self.samples,
                'support': self.support, 'offset': round(self.offset, 6),
                'residual_width': round(self.residual_width, 6),
                'historical_mae': None if self.historical_mae is None else round(self.historical_mae, 6),
                'historical_samples': self.historical_samples,
                'late_samples': self.late_samples, 'reasons': list(self.reasons)}


@dataclass(frozen=True, slots=True)
class watch_CalibrationPolicy:
    """全台 + 分姿态校准依据的完整快照，可随签名单据回放。"""
    areas: tuple[watch_AreaBasis, ...]
    global_samples: int
    global_offset: float
    global_residual_width: float
    cutoff: str                     # 校准截止时点（ISO，含时区）
    policy_version: str

    def basis_for(self, area):
        for watch_item in self.areas:
            if watch_item.area == area:
                return watch_item
        raise KeyError(area)

    def apply(self, area, forecast):
        return max(0., forecast + self.basis_for(area).offset)

    def band(self, area, forecast):
        watch_width = self.basis_for(area).residual_width
        watch_adjusted = self.apply(area, forecast)
        return watch_adjusted - watch_width, watch_adjusted + watch_width

    def public(self):
        return {'policy_version': self.policy_version, 'cutoff': self.cutoff,
                'global': {'samples': self.global_samples, 'offset': round(self.global_offset, 6),
                           'residual_width': round(self.global_residual_width, 6)},
                'areas': [watch_item.public() for watch_item in self.areas]}


@dataclass(frozen=True, slots=True)
class watch_BandVerdict:
    reference: str
    area: str
    lower: float
    upper: float
    cutoff: float
    position: str                   # BELOW_CUTOFF | CROSSES_CUTOFF | ABOVE_CUTOFF
    reasons: tuple[str, ...]

    def public(self):
        return {'reference': self.reference, 'area': self.area,
                'lower': round(self.lower, 6), 'upper': round(self.upper, 6),
                'cutoff': round(self.cutoff, 6), 'position': self.position,
                'reasons': list(self.reasons)}
