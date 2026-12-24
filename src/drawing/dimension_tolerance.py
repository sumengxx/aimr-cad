"""Write and verify signed bilateral deviations on a native drawing diameter."""
import math

from bridge.sw_session import cast
from .parameter_drawing import read_dimension

SW_TOL_BILATERAL = 2


class ToleranceMismatch(RuntimeError):
    pass


def _tolerance(display):
    dimension = cast(display.GetDimension2(0), 'IDimension')
    return cast(dimension.Tolerance, 'IDimensionTolerance')


def _signed_value(result):
    if not isinstance(result, (tuple, list)) or len(result) != 2 or not math.isfinite(result[1]):
        raise ToleranceMismatch(f'Tolerance API did not return a finite deviation: {result!r}')
    return float(result[1])*1000, int(result[0])


def observe_diameter(display):
    row = read_dimension(display)
    annotation = cast(display.GetAnnotation(), 'IAnnotation')
    tolerance = _tolerance(display)
    minimum, min_status = _signed_value(tolerance.GetMinValue2(0.))
    maximum, max_status = _signed_value(tolerance.GetMaxValue2(0.))
    return dict(row, dimension_type=int(display.Type2), dangling=annotation.IsDangling(),
                overridden=display.GetOverride(), shown=display.ShowDimensionValue,
                tolerance_type=int(tolerance.Type), deviation_mm=[minimum, maximum],
                api_status=[min_status, max_status], precision=int(display.GetPrimaryTolPrecision2()))


def verify_diameter(display, nominal_mm, deviations_mm, *, digits=3):
    row = observe_diameter(display)
    values = [row['value_mm'], *row['deviation_mm']]
    wanted = [nominal_mm, *deviations_mm]
    if (row['dimension_type'] != 6 or row['dangling'] is not False or row['overridden'] is not False
            or row['shown'] is not True or row['tolerance_type'] != SW_TOL_BILATERAL
            or row['api_status'] != [0, 0] or row['precision'] != digits
            or any(not math.isclose(a,b,rel_tol=0,abs_tol=.00001) for a,b in zip(values,wanted,strict=True))):
        raise ToleranceMismatch(f'Native diameter or tolerance differs from the contract: {row!r}, expected {wanted!r}')
    return row


def set_bilateral(display, nominal_mm, deviations_mm, *, digits=3):
    lower, upper = deviations_mm
    if not (math.isfinite(lower) and math.isfinite(upper) and lower <= upper):
        raise ValueError('Bilateral deviations must be finite and ordered')
    row = read_dimension(display)
    if (display.Type2 != 6 or not math.isclose(row['value_mm'],nominal_mm,rel_tol=0,abs_tol=.00001)
            or display.GetOverride() is not False or display.ShowDimensionValue is not True):
        raise ToleranceMismatch(f'Unverified target diameter: {row!r}')
    tolerance = _tolerance(display)
    tolerance.Type = SW_TOL_BILATERAL
    if int(tolerance.Type)!=SW_TOL_BILATERAL:
        raise ToleranceMismatch('SolidWorks did not switch the drawing diameter to bilateral tolerance')
    # The configuration-scoped SetValues2 returned False for this drawing reference dimension.
    if not tolerance.SetValues(lower/1000,upper/1000):
        raise ToleranceMismatch('SolidWorks refused configuration-free drawing tolerance values')
    display.SetPrecision3(digits,digits,digits,digits)
    return verify_diameter(display,nominal_mm,deviations_mm,digits=digits)
