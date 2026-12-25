import unittest
import numpy as np
from ocean.data import Var,Problem
from ocean.quality import check
from ocean.calculations import calculate

def V(name,values,dims,units='',**attrs):
    a=np.asanyarray(values)
    return Var(name,dims,a.shape,a.dtype,{'units':units,**attrs},lambda ix,a=a:a[ix])

def D(*variables):return {v.name:v for v in variables}

class QualityTests(unittest.TestCase):
    def test_duplicate_missing_and_nominal_independent(self):
        vs=D(V('time',[0,1,1,4],['t'],'hours since 2025-04-01 00:00:00'),V('temp',[20,np.nan,21,22],['t'],'degC'))
        q=check(vs,{'var':'temp','coordinate':'time','nominal_interval':1,'interval_unit':'h','gap_threshold':2,'lower':20.5,'upper':21.5,'missing_run_threshold':1})
        self.assertEqual(q['summary']['total'],4);self.assertEqual(q['summary']['valid'],3);self.assertEqual(q['summary']['missing'],1)
        self.assertEqual(q['summary']['duplicate_records'],1);self.assertEqual(q['summary']['reversals'],0);self.assertEqual(q['summary']['anomalies'],2)
        self.assertEqual(q['nominal']['expected_slots'],5);self.assertEqual(q['nominal']['occupied_slots'],3);self.assertEqual(q['nominal']['absent_slots'],2)
        self.assertEqual(q['nominal']['off_grid_records'],0);self.assertEqual(q['gaps'][0]['interval'],3)
        self.assertEqual(q['missing_runs'][0]['records'],1)
        np.testing.assert_array_equal(vs['temp'].take(),[20,np.nan,21,22])
        self.assertIsNone(check(vs,{'var':'temp','coordinate':'time'})['nominal'])
    def test_multilayer_invalid_reversal_runs(self):
        vs=D(V('time',[0,2,1,np.nan,8],['t'],'hours since 2025-04-01'),V('temp',[[1,np.nan,np.nan,3,5],[2,np.nan,np.nan,4,np.nan]],['z','t']))
        q=check(vs,{'var':'temp','coordinate':'time','interval_unit':'h','gap_threshold':1.5})
        self.assertEqual(q['summary']['total'],10);self.assertEqual(q['summary']['missing'],5)
        self.assertEqual(q['summary']['coordinate_invalid'],1);self.assertEqual(q['summary']['reversals'],1)
        self.assertEqual(q['summary']['all_missing_records'],2);self.assertEqual(q['summary']['missing_runs'],1)
        self.assertIsNone(q['missing_runs'][0]['duration'])
        self.assertEqual(q['intervals']['count'],1)
        with self.assertRaises(Problem):check(vs,{'var':'temp','coordinate':'time','nominal_interval':1,'ranges':{'t':[0,5,2]}})
    def test_numeric_coordinate_off_grid_and_slice(self):
        vs=D(V('depth',[0,10,20,35,50],['z'],'m'),V('temp',[1,2,np.nan,4,5],['z']))
        q=check(vs,{'var':'temp','coordinate':'depth','interval_unit':'native','nominal_interval':10,'ranges':{'z':[1,5,1]}})
        self.assertEqual(q['nominal']['expected_slots'],5);self.assertEqual(q['nominal']['off_grid_records'],1);self.assertEqual(q['nominal']['absent_slots'],2)
        self.assertEqual(q['summary']['coordinate_records'],4)
    def test_no_coordinate(self):
        q=check(D(V('temp',[1,2,np.nan],['t'])),{'var':'temp'})
        self.assertEqual(q['summary']['missing'],1);self.assertIsNone(q['nominal']);self.assertIsNone(q['summary']['duplicate_records'])

class Calculations(unittest.TestCase):
    def test_velocity_cardinal_and_mean(self):
        vs=D(V('u',[0,1000,0,-1000,0,np.nan,1000,-1000],['t'],'mm/s'),V('v',[1,0,-1,0,0,1,0,0],['t'],'m/s'))
        out,summary=calculate(vs,{'method':'velocity','u':'u','v':'v'})
        np.testing.assert_array_equal(out['current_speed'].take(),[1,1,1,1,0,np.nan,1,1])
        np.testing.assert_array_equal(out['current_direction'].take(),[0,90,180,270,np.nan,np.nan,90,270])
        vs=D(V('u',[1,-1],['t'],'m/s'),V('v',[0,0],['t'],'m/s'))
        _,summary=calculate(vs,{'method':'velocity','u':'u','v':'v'})
        self.assertAlmostEqual(summary['details']['mean_speed'],1);self.assertAlmostEqual(summary['details']['mean_vector_speed'],0)
    def test_velocity_misaligned(self):
        vs=D(V('u',[1,2],['axis0'],'m/s'),V('v',[3,4],['axis0'],'m/s'),V('x',[0,1],['axis0'],'m'),V('y',[0,2],['axis0'],'m'))
        with self.assertRaises(Problem):calculate(vs,{'method':'velocity','u':'u','v':'v'})
        with self.assertRaises(Problem):calculate(vs,{'method':'velocity','u':'u','v':'v','u_coordinates':{'axis0':'x'},'v_coordinates':{'axis0':'y'},'confirm_aligned':True})
        out,_=calculate(vs,{'method':'velocity','u':'u','v':'v','u_coordinates':{'axis0':'x'},'v_coordinates':{'axis0':'x'}})
        self.assertIn('x',out)
        vs2=D(V('u',[1,2],['t'],'m/s'),V('v',[3,4],['z'],'m/s'))
        with self.assertRaises(Problem):calculate(vs2,{'method':'velocity','u':'u','v':'v','confirm_aligned':True})
    def test_anomaly_baseline_independent_and_cf(self):
        vs=D(V('time',[0,1,2,3],['t'],'days since 2025-02-28',calendar='360_day'),V('depth',[5,10],['z'],'m'),V('temp',[[10,14,30,40],[np.nan,20,30,40]],['z','t'],'degC'))
        q={'method':'anomaly','var':'temp','time_var':'time','baseline_start':'2025-02-28','baseline_end':'2025-02-29','min_samples':2,'ranges':{'t':[2,4,1]}}
        out,summary=calculate(vs,q)
        np.testing.assert_array_equal(out['temperature_anomaly'].take(),[[18,28],[np.nan,np.nan]])
        np.testing.assert_array_equal(out['baseline_count'].take(),[2,1])
        np.testing.assert_array_equal(out['baseline_mean'].take(),[12,np.nan])
        self.assertEqual(summary['details']['insufficient_cells'],1);self.assertIn('time',out);self.assertIn('depth',out)
        out2,_=calculate(vs,{**q,'ranges':{'t':[3,4,1]}})
        np.testing.assert_array_equal(out2['baseline_mean'].take(),out['baseline_mean'].take())
        np.testing.assert_array_equal(vs['temp'].take(),[[10,14,30,40],[np.nan,20,30,40]])
    def test_units_safe(self):
        vs=D(V('temp',[0,100,np.nan],['t'],'degC'),V('pres',[1,2],['z'],'dbar'))
        out,_=calculate(vs,{'method':'convert','var':'temp','target_unit':'K'})
        np.testing.assert_allclose(out['converted'].take(),[273.15,373.15,np.nan],equal_nan=True)
        with self.assertRaises(Problem):calculate(vs,{'method':'convert','var':'pres','target_unit':'m'})
        out,_=calculate(vs,{'method':'convert','var':'pres','target_unit':'Pa'})
        np.testing.assert_array_equal(out['converted'].take(),[10000,20000])
    def test_layer_sample_and_thickness(self):
        vs=D(V('depth',[5,25],['z'],'m'),V('dz',[10,30],['z'],'m'),V('temp',[[25,25],[15,np.nan]],['z','t'],'degC'),V('time',[0,1],['t'],'hours since 2025-01-01'))
        q={'method':'layer_mean','var':'temp','depth_var':'depth','lower':0,'upper':40}
        out,_=calculate(vs,{**q,'weight':'sample'})
        np.testing.assert_array_equal(out['layer_average'].take(),[20,25]);np.testing.assert_array_equal(out['layer_coverage'].take(),[1,.5])
        result,_=calculate(vs,{**q,'weight':'thickness','thickness_var':'dz'})
        np.testing.assert_array_equal(result['layer_average'].take(),[17.5,25])
        np.testing.assert_array_equal(result['layer_coverage'].take(),[1,.25]);self.assertIn('time',result)
    def test_integral_no_extrapolation_or_bridge(self):
        vs=D(V('depth',[0,10,20,50],['z'],'m'),V('temp',[10,20,np.nan,40],['z'],'degC'))
        out,_=calculate(vs,{'method':'layer_mean','var':'temp','depth_var':'depth','lower':-10,'upper':60,'weight':'integral','gap_threshold':15})
        self.assertAlmostEqual(float(out['layer_average'].take()),15)
        self.assertAlmostEqual(float(out['layer_coverage'].take()),10/70)

if __name__=='__main__':unittest.main()
