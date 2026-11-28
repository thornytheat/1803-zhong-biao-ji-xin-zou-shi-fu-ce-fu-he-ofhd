from dataclasses import replace
from datetime import timedelta

import pytest

from beatfolio.balance_signals.service import watch_support_check
from beatfolio.calibration_policy.service import (
    watch_build_calibration_policy, watch_classify_band, watch_late_calibration_deliveries,
    watch_area_error_table,
)
from beatfolio.calibration_policy.contracts import watch_MIN_AREA_SUPPORT
from beatfolio.chronometer_queue.service import watch_build_plan, watch_band_routes
from beatfolio.chronometer_queue.rules import watch_judge
from beatfolio.profile import watch_AREA_NAMES, watch_BASE_CAPACITY
from beatfolio.rate_huber.service import watch_paired


def test_each_pose_gets_its_own_calibration_basis(session):
    policy = session.policy
    assert {item.area for item in policy.areas} == set(watch_AREA_NAMES)
    by_area = {item.area: item for item in policy.areas}
    # 本班校准窗三个姿态均有 >=8 个成熟样本，应独立校准而非全台一刀切。
    assert all(item.basis == 'AREA_CALIBRATED' and item.samples >= watch_MIN_AREA_SUPPORT
               for item in policy.areas)
    offsets = {item.offset for item in policy.areas}
    assert len(offsets) > 1
    # 分姿态修正量与直接从校准残差算出的中位数一致。
    table = watch_area_error_table(session.calibration_pairs)
    from statistics import median
    for area, cases in table.items():
        assert by_area[area].offset == pytest.approx(
            median(target - forecast for forecast, target, _ in cases))


def test_sparse_pose_falls_back_to_global_calibration(session):
    # 单独校准样本太少会耽误急单：支持不足时显式回退全台校准并挂复核原因。
    pairs = session.calibration_pairs
    kept = [(forecast, row) for forecast, row in pairs
            if row.area != watch_AREA_NAMES[0]]
    sparse = list(kept)
    anchor = next((forecast, row) for forecast, row in pairs if row.area == watch_AREA_NAMES[0])
    sparse.append((anchor[0], replace(anchor[1], reference='SPARSE-1')))
    policy = watch_build_calibration_policy(
        sparse, session.source.rows, session.clock, session.validation)
    basis = policy.basis_for(watch_AREA_NAMES[0])
    assert basis.basis == 'GLOBAL_FALLBACK' and basis.support == 'LOW_SUPPORT'
    assert basis.samples == 1 and 'AREA_LOW_SUPPORT' in basis.reasons
    assert basis.offset == pytest.approx(policy.global_offset)
    # 其余姿态样本仍足够，保持独立校准。
    assert policy.basis_for(watch_AREA_NAMES[1]).basis == 'AREA_CALIBRATED'


def test_pose_without_any_mature_sample_uses_global_basis(session):
    pairs = [(forecast, row) for forecast, row in session.calibration_pairs
             if row.area != watch_AREA_NAMES[2]]
    policy = watch_build_calibration_policy(
        pairs, session.source.rows, session.clock, session.validation)
    basis = policy.basis_for(watch_AREA_NAMES[2])
    assert basis.basis == 'GLOBAL_FALLBACK' and basis.support == 'NO_LABELS'
    assert basis.samples == 0 and 'AREA_NO_MATURE_SAMPLE' in basis.reasons
    assert policy.apply(watch_AREA_NAMES[2], 10.0) == pytest.approx(10.0 + policy.global_offset)


def test_empty_calibration_window_fails_closed(session):
    with pytest.raises(ValueError, match='成熟样本'):
        watch_build_calibration_policy(
            [], session.source.rows, session.clock, session.validation)


def test_late_samples_after_cutoff_never_enter_calibration(session):
    # 校准截止后入账的晚到样本不参与本班校准，只在依据里留痕。
    clock = session.clock
    late_rows = tuple(
        replace(row, reference=f'LATE-{i}', received=clock.calibration_end + timedelta(hours=2),
                resolved=clock.calibration_end + timedelta(hours=3))
        for i, row in enumerate(session.replay.calibration.booked[:4]))
    late_areas = [row.area for row in late_rows]
    tally = watch_late_calibration_deliveries(session.source.rows + late_rows, clock)
    assert sum(tally.values()) >= len(late_rows)
    # 把晚到记录混进回放数据，策略样本数与不含晚到记录时完全一致。
    policy_before = session.policy
    policy_after = watch_build_calibration_policy(
        session.calibration_pairs, session.source.rows + late_rows, clock, session.validation)
    for area in watch_AREA_NAMES:
        before = policy_before.basis_for(area)
        after = policy_after.basis_for(area)
        assert after.samples == before.samples
        assert after.late_samples == before.late_samples + late_areas.count(area)


def test_band_crossing_cutoff_routes_to_manual_review(session):
    verdict_cross = watch_classify_band('X1', watch_AREA_NAMES[0], (12.0, 14.0), 13.0)
    assert verdict_cross.position == 'CROSSES_CUTOFF'
    assert verdict_cross.reasons == ('BAND_CROSSES_CUTOFF',)
    verdict_below = watch_classify_band('X2', watch_AREA_NAMES[0], (4.0, 12.9), 13.0)
    assert verdict_below.position == 'BELOW_CUTOFF'
    verdict_above = watch_classify_band('X3', watch_AREA_NAMES[0], (13.1, 20.0), 13.0)
    assert verdict_above.position == 'ABOVE_CUTOFF' and verdict_above.reasons == ()


def test_plan_holds_band_routing_invariants(session):
    plan = watch_build_plan(session.candidates, watch_BASE_CAPACITY, policy=session.policy)
    verdicts = watch_band_routes(session.candidates, session.policy)
    for placement in plan.queue:
        verdict = verdicts[placement.candidate.reference]
        if verdict.position == 'CROSSES_CUTOFF':
            # 跨线机芯必须人工覆核且不占名额。
            assert placement.state == 'manual' and placement.units == 0
        elif verdict.position == 'BELOW_CUTOFF':
            # 区间整段在线下不占恒温台名额。
            assert placement.state == 'monitor' and placement.units == 0
        assert placement.units == 0 or placement.state == 'scheduled'
    crossing = sum(v.position == 'CROSSES_CUTOFF' for v in verdicts.values())
    assert crossing >= 1
    assert plan.summary()['used'] + plan.summary()['remaining'] == watch_BASE_CAPACITY


def test_band_verdict_is_rebuilt_per_candidate_from_policy(session):
    # judge 与 build_plan 对同一单据的区间判定必须一致。
    policy = session.policy
    for ticket in session.replay.live[:6]:
        signal = session.live_signals[ticket.reference]
        candidate = watch_judge(
            ticket, signal, session.calibration,
            watch_support_check(signal, session.geometry,
                                {row.area for row in session.training}),
            session.model, policy)
        verdict = watch_classify_band(
            ticket.reference, ticket.area, candidate.band, candidate.cutoff)
        assert session.band_verdicts[ticket.reference].position == verdict.position
        if verdict.position == 'CROSSES_CUTOFF':
            assert 'BAND_CROSSES_CUTOFF' in candidate.reasons


def test_policy_snapshot_is_embedded_in_signed_evidence(session):
    document = session.document()
    # 源数据更新使依据变化时，随签发留存的快照仍能回放当时依据。
    assert document['evidence']['calibration_policy'] == session.policy.public()
    assert len(document['band_routing']) == len(session.candidates)
    basis = next(item for item in document['evidence']['calibration_policy']['areas']
                 if item['area'] == watch_AREA_NAMES[0])
    assert {'basis', 'samples', 'offset', 'residual_width', 'historical_mae',
            'late_samples', 'reasons'} <= set(basis)


def test_changed_source_invalidates_preview_fingerprint(session):
    # TRAP-54 在新依据链路上同样成立：输入变化 → 依据变化 → 旧预览指纹作废。
    before_key, _, _ = session.preview()
    shifted_clock = replace(session.clock,
                            calibration_end=session.clock.calibration_end + timedelta(days=1))
    from beatfolio.position_book.service import watch_for_decision
    from beatfolio.balance_signals.service import watch_signal_row
    replay = watch_for_decision(session.source.rows, shifted_clock)
    cal_rows = tuple(watch_signal_row(row) for row in replay.calibration.booked)
    shifted_policy = watch_build_calibration_policy(
        watch_paired(session.model, cal_rows), session.source.rows, shifted_clock, session.validation)
    assert shifted_policy.public() != session.policy.public()
    # data_key 绑定依据快照，依据变化必然带动预览指纹变化。
    from beatfolio.atelier_signoff.service import watch_fingerprint
    changed_data_key = watch_fingerprint(
        {'payload': session.source.digest, 'window': {'moved': True},
         'estimator': session.model.describe(),
         'calibration_policy': shifted_policy.public(), 'policy': 'beatfolio-2'})
    assert changed_data_key != session.data_key
    assert watch_fingerprint({'source': changed_data_key,
                              'scenario': {'capacity': watch_BASE_CAPACITY, 'unavailable': []}}) != before_key
