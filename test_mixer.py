import json
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch
import main


def source(index, pid, name, levels, role="music"):
    return dict(index=index,volume={str(i):dict(value=x) for i,x in enumerate(levels)},
                properties={"application.name":name, "application.process.id":str(pid),
                            "media.role":role,"object.serial":str(index+100)})


class MixerTest(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.rows={7:source(7,34,"Bookside",[32000,28000]), 8:source(8,55,"Race",[60000,50000],"game"),
                   9:source(9,12,"Discord",[65536]), 10:source(10,16,"Browser",[30000])}
        self.calls=[]
        self.plugin=main.Plugin()
        await self.plugin._main()
        self.m=self.plugin.mixer
        self.key="8:108:55"
        patch.object(main,"run",side_effect=self.audio).start()
        self.plugin.offline.pid=lambda:34
        self.m.worker_pid=self.plugin.offline.pid
        self.addCleanup(patch.stopall)
        self.addAsyncCleanup(self.plugin._unload)

    async def audio(self,*args):
        if args==("pactl","-f","json","list","sink-inputs"):
            return json.dumps(list(self.rows.values()))
        self.assertEqual(args[:2],("pactl","set-sink-input-volume"))
        key=int(args[2])
        self.calls.append(key)
        values=list(self.rows[key]["volume"].values())
        self.assertEqual(len(args)-3,len(values))
        for entry,val in zip(values,args[3:]):
            entry["value"]=int(val)
        return ""

    def values(self,index):
        return [x["value"] for x in self.rows[index]["volume"].values()]

    async def set_mix(self,pos):
        self.assertEqual(await self.plugin.balance(self.key,pos),"")

    async def test_full_sweep(self):
        for pos in range(101):
            await self.set_mix(pos)
            self.assertEqual(self.values(7),[round(v*min(1,(100-pos)/50)) for v in (32000,28000)])
            self.assertEqual(self.values(8),[round(v*min(1,pos/50)) for v in (60000,50000)])
        self.assertEqual(set(self.calls),{7,8})
        self.assertEqual(self.values(9),[65536])

    async def test_swap_and_restore(self):
        await self.set_mix(100)
        self.assertEqual(self.values(7),[0,0])
        await self.set_mix(0)
        self.assertEqual(self.values(7),[32000,28000])
        self.assertEqual(self.values(8),[0,0])
        await self.set_mix(50)
        self.assertEqual(self.values(8),[60000,50000])
        self.assertFalse(self.m.changed)

    async def test_unload(self):
        await self.set_mix(100)
        await self.plugin._unload()
        self.assertEqual(self.values(7),[32000,28000])

    async def test_switch_game(self):
        await self.set_mix(10)
        await self.plugin.balance("10:110:16",50)
        self.assertEqual(self.values(8),[60000,50000])
        self.assertEqual(self.values(10),[30000])

    async def test_external_change(self):
        await self.set_mix(25)
        self.rows[8]["volume"]["0"]["value"]=45780
        snap=await self.m.snapshot(34)
        self.assertEqual(snap["position"],50)
        self.assertEqual(self.values(8),[45780,25000])

    async def test_selection_and_reopen(self):
        await self.set_mix(40)
        s=await self.m.snapshot(34)
        self.assertEqual((s["position"],s["selected"]),(40,self.key))
        self.assertEqual([o["name"] for o in s["options"]],["Race","Browser"])

    async def test_disappearing_player(self):
        await self.set_mix(0)
        del self.rows[7]
        await self.m.snapshot(34)
        self.assertEqual(self.values(8),[60000,50000])

    async def test_disappearing_game(self):
        await self.set_mix(100)
        del self.rows[8]
        await self.m.snapshot(34)
        self.assertEqual(self.values(7),[32000,28000])

    async def test_reused_index(self):
        await self.set_mix(0)
        self.rows[8]["properties"]["object.serial"]="9999"
        await self.m.reset()
        self.assertEqual(self.calls,[8])

    async def test_invalid(self):
        for pos in (-5,101,False,2.5,"2"):
            self.assertTrue(await self.plugin.balance(self.key,pos))
        for key in ("7:107:34","9:109:12","bogus"):
            self.assertTrue(await self.plugin.balance(key,75))
        self.assertFalse(self.calls)

    async def test_missing_audio(self):
        del self.rows[7]
        self.assertTrue(await self.plugin.balance(self.key,0))
        self.assertFalse(self.calls)

    async def test_three_sliders(self):
        self.assertEqual(await self.plugin.volume("book",self.key,60),"")
        self.assertEqual(await self.plugin.volume("game",self.key,80),"")
        for pos,b,g in [(0,60,0),(25,60,40),(50,60,80),(75,30,80),(100,0,80),(50,60,80)]:
            await self.set_mix(pos)
            self.assertEqual(round(max(self.values(7))*100/65536),b)
            self.assertEqual(round(max(self.values(8))*100/65536),g)
            s=await self.m.snapshot(34)
            self.assertEqual(s["bookVolume"],60)
            self.assertEqual(s["options"][0]["volume"],80)
        self.assertEqual(set(self.calls),{7,8})

    async def test_move_muted_side(self):
        await self.set_mix(100)
        await self.plugin.volume("book",self.key,70)
        self.assertEqual(self.values(7),[0,0])
        await self.set_mix(50)
        self.assertEqual(self.values(7),[45875,40141])
        await self.set_mix(0)
        await self.plugin.volume("game",self.key,25)
        self.assertEqual(self.values(8),[0,0])
        await self.m.reset()
        self.assertEqual(self.values(8),[16384,13653])

    async def test_edit_during_fade(self):
        await self.set_mix(75)
        await self.plugin.volume("book",self.key,40)
        await self.plugin.volume("game",self.key,50)
        self.assertEqual(self.values(7)[0],13107)
        self.assertEqual(self.values(8)[0],32768)
        await self.m.unload()
        self.assertEqual(self.values(7)[0],26214)
        self.assertEqual(self.values(8)[0],32768)

    async def test_drag_through_zero(self):
        for v in [1,0,100]:
            await self.plugin.volume("book",self.key,v)
        self.assertEqual(self.values(7),[65536,57344])
        await self.plugin.volume("game",self.key,0)
        await self.set_mix(25)
        await self.plugin.volume("game",self.key,90)
        self.assertEqual(self.values(8)[0],29491)
        self.assertEqual(self.values(7),[65536,57344])

    async def test_book_only(self):
        del self.rows[8]
        self.assertEqual(await self.plugin.volume("book","",75),"")
        self.assertEqual(self.values(7),[49152,43008])
        self.assertEqual(self.calls,[7])

    async def test_zero_start(self):
        self.rows[7]=source(7,34,"Bookside",[0,0])
        self.assertEqual(await self.plugin.volume("book","",100),"")
        self.assertEqual(self.values(7),[65536,65536])

    async def test_reject_invalid_levels(self):
        for v in [101,-20,False,1.1,"50"]:
            self.assertTrue(await self.plugin.volume("book",self.key,v))
        for side,key in [("game","7:107:34"),("game","9:109:12"),("master",self.key)]:
            self.assertTrue(await self.plugin.volume(side,key,60))
        self.assertFalse(self.calls)

    async def test_reset_volumes_and_balance(self):
        for pos in (0,25,50,75,100):
            await self.plugin.volume("book",self.key,0)
            await self.plugin.volume("game",self.key,35)
            await self.set_mix(pos)
            self.assertEqual(await self.plugin.reset_mix(self.key),"")
            snap=await self.m.snapshot(34)
            self.assertEqual((snap["position"],snap["bookVolume"],snap["options"][0]["volume"]),(50,100,100))
            self.assertEqual(self.values(7),[65536,57344])
            self.assertEqual(self.values(8),[65536,54613])
            self.assertFalse(self.m.changed)
            self.assertEqual(set(self.calls),{7,8})

    async def test_reset_rejects_missing_or_changed_streams(self):
        await self.set_mix(50)
        for key in ("","7:107:34","10:110:16","missing"):
            self.assertTrue(await self.plugin.reset_mix(key))
        del self.rows[7]
        self.assertTrue(await self.plugin.reset_mix(self.key))
        self.assertFalse(self.calls)
