"""Composition tests use synthetic arrays only; no real observation files."""
import io,unittest
import numpy as np
from PIL import Image
from ocean.data import Problem,add_array
from ocean.figures import model,png
from ocean.composite import composite_model,composite_png

def heat(times,depth,z,calendar='standard',units='hours since 2025-04-01 00:00:00 +00:00',depth_units='m',zone=None,reverse=True,style='cells',title='Temperature',depth_name='depth'):
    v={}
    add_array(v,'time',np.asarray(times,dtype=float),{'units':units,'calendar':calendar},['time'])
    add_array(v,depth_name,np.asarray(depth,dtype=float),{'units':depth_units},['depth'])
    add_array(v,'temp',np.asarray(z,dtype=float),{'units':'degC'},['depth','time'])
    time={'enabled':True}
    if zone:time['zone']=zone
    cfg={'mode':'heat','x':'time','y':depth_name,'z':'temp','time':time,
         'options':{'title':title,'reverse_y':reverse,'render_style':style,'color_range':'manual','vmin':0,'vmax':30,'contour_type':'values','contour_values':'5,15,25','isolines':True}}
    return model(v,cfg)

def line(time,values):
    v={}
    add_array(v,'time',np.asarray(time,dtype=float),{'units':'hours since 2025-04-01 00:00:00 +00:00'},['time'])
    add_array(v,'speed',np.asarray(values,dtype=float),{'units':'m/s'},['time'])
    return model(v,{'mode':'line','x':'time','y':'speed','time':{'enabled':True},'options':{'title':'Speed'}})

class Composite(unittest.TestCase):
    def setUp(self):
        self.a=np.array([[4,np.nan,8],[12,15,18]],float)
        self.b=np.array([[10,20],[22,28]],float)

    def test_shared_axes_unequal_grids_no_new_values(self):
        a=heat([0,1,2],[10,20],self.a,title='A')
        b=heat([4,6],[30,50],self.b,title='B',style='both')
        old_a=a[1]['z'].copy();old_b=b[1]['z'].copy()
        s,p=composite_model([a,b],dict(rows=2,cols=1,share_time=True,share_depth=True))
        self.assertEqual(s['display']['resource']['points'],10)
        self.assertEqual(s['display']['depth_bounds'],[50.,5.])
        self.assertEqual(s['layout']['xaxis']['range'],s['layout']['xaxis2']['range'])
        self.assertEqual(s['layout']['yaxis']['range'],s['layout']['yaxis2']['range'])
        self.assertEqual(s['layout']['xaxis2']['matches'],'x')
        self.assertEqual(s['layout']['yaxis2']['matches'],'y')
        self.assertEqual(s['layout']['xaxis']['tickvals'],s['layout']['xaxis2']['tickvals'])
        self.assertEqual(s['data'][0]['z'],a[0]['data'][0]['z'])
        np.testing.assert_allclose(p['panels'][0]['z'],old_a,equal_nan=True)
        np.testing.assert_allclose(p['panels'][1]['z'],old_b,equal_nan=True)
        self.assertTrue(np.isnan(self.a[0,1]))
        self.assertEqual([x['text'] for x in s['layout']['annotations'] if x.get('xref')=='paper'],['(a) A','(b) B'])

    def test_mismatches_and_layout_validation(self):
        a=heat([0,1,2],[10,20],self.a)
        cases=[
            (heat([0,1],[10,20],self.b,units='hours since 2025-04-01 00:00:00'),{'share_time':True}),
            (heat([0,1],[10,20],self.b,zone='Asia/Shanghai'),{'share_time':True}),
            (heat([0,1],[10,20],self.b,calendar='360_day',units='days since 2001-01-01'),{'share_time':True}),
            (heat([0,1],[10,20],self.b,depth_units='km'),{'share_depth':True}),
            (heat([0,1],[10,20],self.b,depth_units='dbar',depth_name='pressure'),{'share_depth':True}),
            (heat([0,1],[10,20],self.b,reverse=False),{'share_depth':True}),
            (line([0,1],[1,2]),{'share_depth':True}),
        ]
        for b,cfg in cases:
            with self.subTest(cfg=cfg),self.assertRaises(Problem):composite_model([a,b],cfg)
        for cfg in [dict(rows=1,cols=1),dict(rows=4,cols=2),dict(rows=1.5),dict(share_time='yes')]:
            with self.assertRaises(Problem):composite_model([a,a],cfg)
        with self.assertRaises(Problem):composite_model([a]*7,{})

    def test_non_gregorian_and_timezone(self):
        a=heat([0,1,2],[10,20],self.a,calendar='360_day',units='days since 2001-02-28')
        b=heat([4,6],[10,20],self.b,calendar='360_day',units='days since 2001-02-28')
        s,p=composite_model([a,b],{'share_time':True})
        self.assertEqual(s['layout']['xaxis']['type'],'linear')
        self.assertTrue(any('02-29' in t or '02-30' in t for t in s['layout']['xaxis']['ticktext']))
        self.assertEqual(s['layout']['xaxis']['range'],s['layout']['xaxis2']['range'])
        a=heat([0,1,2],[10,20],self.a,zone='UTC')
        b=heat([0,1],[10,20],self.b)
        s,p=composite_model([a,b],{'share_time':True})
        self.assertEqual(s['layout']['xaxis']['type'],'date')
        self.assertEqual(s['layout']['xaxis']['range'],s['layout']['xaxis2']['range'])
        # Real displayed time in Asia/Shanghai is not an 8-hour position shift;
        # shared date traces carry UTC instants and local tick labels.
        a=heat([0,.0001,2],[10,20],self.a,zone='Asia/Shanghai')
        b=heat([0,1],[10,20],self.b,zone='Asia/Shanghai')
        s,p=composite_model([a,b],{'share_time':True})
        self.assertEqual(s['data'][0]['x'][0],'2025-04-01T00:00:00Z')
        self.assertEqual(s['data'][0]['x'][1],'2025-04-01T00:00:00.360000Z')
        self.assertIn('08:00',s['layout']['xaxis']['ticktext'][0])
        self.assertIn('UTC',s['data'][0]['hovertemplate'])

    def test_multimode_colorbars_and_true_png(self):
        a=heat([0,1,2],[10,20],self.a,style='both',title='温度')
        b=line([1,2,3],[1,2,3])
        c=heat([0,1],[10,20],self.b,style='points',title='原点')
        s,p=composite_model([a,b,c],dict(rows=2,cols=2,share_time=True))
        self.assertTrue(s['layout']['xaxis2']['matches']=='x')
        self.assertTrue(s['layout']['xaxis3']['matches']=='x')
        bars=[t.get('colorbar',t.get('marker',{}).get('colorbar')) for t in s['data']]
        bars=[b for b in bars if b]
        self.assertEqual(len(bars),2)
        self.assertNotEqual(bars[0]['y'],bars[1]['y'])
        for t in s['data']:self.assertIn(t['xaxis'],('x','x2','x3'))
        with Image.open(io.BytesIO(composite_png(p,{'dpi':300,'width':6,'height':4}))) as im:
            self.assertEqual(im.size,(1800,1200));self.assertAlmostEqual(im.info['dpi'][0],300,delta=.1)
            self.assertGreater(np.asarray(im.convert('RGB')).std(),10)
        with Image.open(io.BytesIO(composite_png(p,{'width':5,'height':3}))) as im:
            self.assertEqual(im.size,(3000,1800));self.assertAlmostEqual(im.info['dpi'][0],600,delta=.1)
        with Image.open(io.BytesIO(composite_png(composite_model([b],{})[1]))) as im:
            self.assertEqual(im.size,(7200,4800));self.assertAlmostEqual(im.info['dpi'][0],600,delta=.1)
        with self.assertRaises(Problem):composite_png(p,{'dpi':1200,'width':30,'height':30})
        with Image.open(io.BytesIO(png(a[1],{'dpi':100,'width':4,'height':3}))) as im:self.assertEqual(im.size,(400,300))
        np.testing.assert_allclose(a[1]['z'],self.a,equal_nan=True)

    def test_total_resource(self):
        a=heat([0,1,2],[10,20],self.a)
        big={**a[1],'z':np.empty((300,300))}
        with self.assertRaisesRegex(Problem,'45万'):
            composite_model([(a[0],big)]*6,{})
    
if __name__=='__main__':unittest.main()
