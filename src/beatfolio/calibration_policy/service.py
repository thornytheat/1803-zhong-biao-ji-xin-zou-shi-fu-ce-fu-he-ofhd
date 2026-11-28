from collections import defaultdict
from statistics import median

from .contracts import watch_AreaBasis, watch_BandVerdict, watch_CalibrationPolicy, watch_MIN_AREA_SUPPORT
from ..bench_replay.calibration import watch_residual_radius
from ..profile import watch_AREA_NAMES

watch_POLICY_VERSION = 'pose-calibration-1'


def watch_mature_pairs(pairs):
    """只保留已成熟且未截尾的校准样本，晚到样本在时间窗回放阶段已被剔除。"""
    return [(forecast, row) for forecast, row in pairs
            if row.target is not None and not row.censored]


def watch_area_error_table(pairs):
    watch_table = defaultdict(list)
    for forecast, row in watch_mature_pairs(pairs):
        watch_table[row.area].append((float(forecast), float(row.target), row.reference))
    return watch_table


def watch_late_calibration_deliveries(records, clock):
    """事件发生在校准区间内、却在校准截止之后才入账的单据（任何修订版本）。

    这些晚到样本不参与本班校准，只用于在依据中留痕。
    """
    watch_late = defaultdict(set)
    for row in records:
        if (clock.fit_end <= row.happened < clock.calibration_end
                and row.received > clock.calibration_end):
            watch_late[row.area].add(row.reference)
    return {area: len(codes) for area, codes in watch_late.items()}


def watch_historical_error(validation):
    """从留出窗复核结果取每个姿态的历史复测误差（MAE）与样本支持。"""
    return {stratum['area']: (stratum['loss'], stratum['n']) for stratum in validation.strata}


def watch_build_calibration_policy(pairs, records, clock, validation):
    """按姿态决定校准依据：样本足够用本班分姿态校准，否则回退全台校准。

    全台校准容易盖住个别姿态偏差；单独校准在成熟样本太少时会耽误急单，
    因此以显式的最小样本支持在两者间切换，并把切换原因写入依据。
    """
    watch_table = watch_area_error_table(pairs)
    watch_all = [item for group in watch_table.values() for item in group]
    if not watch_all:
        raise ValueError('校准窗没有成熟样本，无法形成校准依据')
    watch_global_residuals = [target - forecast for forecast, target, _ in watch_all]
    watch_global_offset = median(watch_global_residuals)
    watch_global_width = watch_residual_radius(
        [error - watch_global_offset for error in watch_global_residuals])
    watch_late = watch_late_calibration_deliveries(records, clock)
    watch_history = watch_historical_error(validation)

    watch_bases = []
    for area in watch_AREA_NAMES:
        watch_cases = watch_table.get(area, [])
        watch_count = len(watch_cases)
        watch_late_count = watch_late.get(area, 0)
        watch_hist_mae, watch_hist_n = watch_history.get(area, (None, 0))
        watch_reasons = []
        if watch_count == 0:
            watch_bases.append(watch_AreaBasis(
                area, 'GLOBAL_FALLBACK', 0, 'NO_LABELS', watch_global_offset,
                watch_global_width, watch_hist_mae, watch_hist_n, watch_late_count,
                ('AREA_NO_MATURE_SAMPLE', 'CALIBRATION_REVIEW')))
            continue
        watch_residuals = [target - forecast for forecast, target, _ in watch_cases]
        watch_area_offset = median(watch_residuals)
        watch_area_width = watch_residual_radius(
            [error - watch_area_offset for error in watch_residuals])
        if watch_count < watch_MIN_AREA_SUPPORT:
            watch_reasons.append('AREA_LOW_SUPPORT')
            watch_bases.append(watch_AreaBasis(
                area, 'GLOBAL_FALLBACK', watch_count, 'LOW_SUPPORT', watch_global_offset,
                watch_global_width, watch_hist_mae, watch_hist_n, watch_late_count,
                ('AREA_LOW_SUPPORT', 'CALIBRATION_REVIEW')))
            continue
        # 历史姿态误差明显高于全台时，提醒质检员关注分姿态校准的必要性。
        if watch_hist_mae is not None and watch_hist_n >= watch_MIN_AREA_SUPPORT:
            watch_global_mae = median(
                [loss for loss, n in watch_history.values() if loss is not None])
            if watch_hist_mae > watch_global_mae * 1.25:
                watch_reasons.append('POSE_ERROR_ELEVATED')
        watch_bases.append(watch_AreaBasis(
            area, 'AREA_CALIBRATED', watch_count, 'ENOUGH_SUPPORT', watch_area_offset,
            watch_area_width, watch_hist_mae, watch_hist_n, watch_late_count,
            tuple(watch_reasons)))

    return watch_CalibrationPolicy(
        tuple(watch_bases), len(watch_all), watch_global_offset, watch_global_width,
        clock.calibration_end.isoformat(), watch_POLICY_VERSION)


def watch_classify_band(reference, area, band, cutoff):
    """校准区间相对复测线的位置决定路由。

    区间跨过复测线 → 人工覆核；区间整段在线下 → 不占恒温台名额；
    区间整段在线上 → 照常进入容量排队。
    """
    lower, upper = band
    if upper < cutoff:
        return watch_BandVerdict(reference, area, lower, upper, cutoff,
                                 'BELOW_CUTOFF', ('BAND_BELOW_CUTOFF',))
    if lower > cutoff:
        return watch_BandVerdict(reference, area, lower, upper, cutoff,
                                 'ABOVE_CUTOFF', ())
    return watch_BandVerdict(reference, area, lower, upper, cutoff,
                             'CROSSES_CUTOFF', ('BAND_CROSSES_CUTOFF',))
