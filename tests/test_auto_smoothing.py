"""Automatic physical smoothing recommendations; all data are synthetic."""
import copy,io,unittest
import numpy as np
from PIL import Image
from ocean.data import Problem,add_array,summarize
from ocean.figures import model,png,recommend_smoothing

def fixture(x,y,*,xunits='hours since 2025-04-01 00:00:00 +00:00',yunits='m',enable_time=True,z=None):
    x=np.asarray(x,dtype=float);y=np.asarray(y,dtype=float)
    if z is None:z=y[:,None]*0+x[None,:]
    v={}
    add_array(v,'time',x,{'units':xunits,'calendar':'standard'},['time'])
    add_array(v,'depth',y,{'units':yunits},['depth'])
    add_array(v,'z',np.asarray(z,dtype=float),{'units':'degC'},['depth','time'])
    c={'mode':'heat','x':'time','y':'depth','z':'z','time':{'enabled':enable_time},'options':{'render_style':'cells','reverse_y':True}}
    return v,c

class AutoSmoothing(unittest.TestCase):
    def test_irregular_coords_gaussian_and_mean(self):
        v,c=fixture([0,1,4,7],[0,10,30,60])
        before=copy.deepcopy(c);raw=v['z'].take().copy()
        for method,level,mult in [('gaussian','light',1),('gaussian','moderate',2),('mean','light',3),('mean','moderate',5)]:
            q=recommend_smoothing(v,c,level,method)
            self.assertTrue(q['applicable'])
            self.assertEqual(q['axes']['x']['unit'],'h');self.assertEqual(q['axes']['y']['unit'],'m')
            self.assertEqual(q['axes']['x']['spacing'],3);self.assertEqual(q['axes']['y']['spacing'],20)
            self.assertEqual((q['smooth_x'],q['smooth_y']),(3*mult,20*mult))
        self.assertEqual(c,before);np.testing.assert_array_equal(v['z'].take(),raw)
        s,p=model(v,c)
        self.assertEqual(s['display']['smoothing'],'none')

    def test_real_selected_indices_and_physical_units(self):
        v,c=fixture([0,1,4,7,10],[0,.01,.03,.06],yunits='km')
        c['ranges']={'time':[0,5,2],'depth':[1,4,1]}
        q=recommend_smoothing(v,c,'light','gaussian')
        self.assertTrue(q['applicable']);self.assertEqual(q['smooth_x'],5)
        self.assertEqual(q['axes']['y']['unit'],'m');self.assertAlmostEqual(q['smooth_y'],25)
        # Raw decreasing coordinate values and pressure retain their type.
        v,c=fixture([100,70,20],[200,100,0],xunits='min',yunits='kpa',enable_time=False)
        q=recommend_smoothing(v,c,'moderate','mean')
        self.assertAlmostEqual(q['axes']['x']['spacing'],40/60)
        self.assertAlmostEqual(q['smooth_x'],5*(40/60))
        self.assertEqual(q['axes']['y']['unit'],'dbar');self.assertEqual(q['smooth_y'],50)
        # Don't treat pressure as geometric depth.
        self.assertNotEqual(q['axes']['y']['unit'],'m')

    def test_unknown_units_explicit_sample_and_invalid_coords(self):
        v,c=fixture([0,1,4],[3,6,8],xunits='unknown',enable_time=False)
        q=recommend_smoothing(v,c)
        self.assertTrue(q['applicable']);self.assertFalse(q['axes']['x']['enabled'])
        self.assertEqual(q['smooth_x'],0);self.assertIn('物理单位未知',q['axes']['x']['reason'])
        c['options']['x_scale']='samples';q=recommend_smoothing(v,c)
        self.assertTrue(q['axes']['x']['enabled']);self.assertEqual(q['smooth_x'],1)
        self.assertEqual(q['axes']['x']['unit'],'样本')
        for invalid in ([0,0,1],[1,0,2],[0,np.nan,4],[1]):
            v,c=fixture(invalid,[3,6,8])
            q=recommend_smoothing(v,c)
            self.assertFalse(q['applicable']);self.assertEqual(q['smooth_x'],0)
            self.assertFalse(q['axes']['x']['coordinate_valid']);self.assertTrue(q['axes']['x']['reason'])
            self.assertEqual(q['smooth_y'],0)
        v,c=fixture([0,1,2],[0,10,20],xunits='not-time')
        q=recommend_smoothing(v,c);self.assertFalse(q['applicable'])
        self.assertIn('数字时间',q['axes']['x']['reason'])

    def test_unsupported_and_refinement_budget(self):
        v,c=fixture([0,1,2],[0,10,20])
        with self.assertRaises(Problem):recommend_smoothing(v,{**c,'mode':'line'})
        with self.assertRaises(Problem):recommend_smoothing(v,{**c,'options':{'render_style':'points'}})
        with self.assertRaises(Problem):recommend_smoothing(v,c,'max','mean')
        v,c=fixture(list(range(100)),list(range(100)))
        c['options']['interpolate']=8
        q=recommend_smoothing(v,c)
        self.assertFalse(q['applicable']);self.assertIn('15万',q['reason'])
        self.assertEqual(q['smooth_x'],0);self.assertEqual(q['smooth_y'],0)
        v,c=fixture(list(range(400)),list(range(400)))
        q=recommend_smoothing(v,c);self.assertFalse(q['applicable']);self.assertIn('15万',q['reason'])

    def test_missing_gaps_raw_stats_and_actual_export(self):
        x=[0,1,2,100,101,102];y=[0,10,20]
        raw=np.array([[0,2,4,100,102,104],[1,np.nan,5,101,103,105],[2,4,6,102,104,106]],float)
        v,c=fixture(x,y,z=raw)
        original=copy.deepcopy(c);stats=summarize(v['z'].take())
        q=recommend_smoothing(v,c,'light','gaussian')
        self.assertEqual((q['smooth_x'],q['smooth_y']),(1,10))
        self.assertEqual(c,original)
        c['options'].update(smooth=q['method'],smooth_x=q['smooth_x'],smooth_y=q['smooth_y'])
        s,p=model(v,c)
        self.assertEqual(s['display']['smoothing'],'gaussian')
        self.assertEqual(s['display']['raw_missing'],1);self.assertEqual(s['display']['raw_valid'],17)
        self.assertEqual(s['display']['gaps_x'],1)
        t=p['x']-p['x'][0]
        self.assertTrue(np.isnan(p['z'][:,(t>7200)&(t<360000)]).all())
        self.assertTrue(np.isnan(p['z'][1,1]))
        self.assertTrue((p['z'][:,t<=7200][np.isfinite(p['z'][:,t<=7200])]<10).all())
        self.assertTrue((p['z'][:,t>=360000]>95).all())
        np.testing.assert_allclose(np.asarray(s['data'][0]['z'],float),p['z'],equal_nan=True)
        np.testing.assert_allclose(v['z'].take(),raw,equal_nan=True)
        self.assertEqual(summarize(v['z'].take()),stats)
        with Image.open(io.BytesIO(png(p,{'dpi':300,'width':4,'height':3}))) as im:
            self.assertEqual(im.size,(1200,900));self.assertAlmostEqual(im.info['dpi'][0],300,delta=.1)

if __name__=='__main__':unittest.main()
