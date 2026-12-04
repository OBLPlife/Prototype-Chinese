"""Join the independent full scan, editable catalog and built resource manifest."""
import argparse,collections,json,re
from pathlib import Path
import catalog
from render_text import render_text
from resources import rcf_read, sha
from subtitle_layout import strip_actions


def compared_layout(row, archive):
    layout = row.get('subtitle_layout')
    if layout is None:
        return None
    movie = rcf_read(archive, row['asset'])
    assert sha(movie) == layout['patched_sha256'] == row['sha256']
    assert sha(strip_actions(movie, layout)) == layout['source_sha256']
    # Both movie hashes include the release's translated labels. The previous
    # comparison verified them against their actual bytes; compare the actions,
    # placements and script content across releases irrespective of checkout path.
    stable = {k:v for k,v in layout.items() if k not in ('source_sha256','patched_sha256','sources')}
    stable['sources'] = {name:{**data,'source_file':Path(data['source_file']).name}
                         for name,data in layout['sources'].items()}
    return stable

def main():
    p=argparse.ArgumentParser();p.add_argument('--work',required=True,type=Path)
    p.add_argument('--baseline',type=Path,help='Previous release manifest for the same game resources')
    a=p.parse_args()
    scan_dir=catalog.WORKSPACE/'work/PrototypeZh/complete-scan-20261113'
    def unique_pairs(pairs):
        result={}
        for key,value in pairs:
            assert key not in result,('Duplicate JSON key',key)
            result[key]=value
        return result
    for path in (catalog.ROOT/'catalog').rglob('*.json'):
        json.loads(path.read_text('utf8'),object_pairs_hook=unique_pairs)
    scan=json.loads((scan_dir/'scan.json').read_text('utf8'));assert not scan['errors']
    manifest=json.loads((a.work/'package/manifest.json').read_text('utf8'))
    resources=manifest['resources'];byasset={r['asset']:r for r in resources}
    baseline=a.baseline or a.work.parent/'build-0.2.14/package/manifest.json'
    previous=json.loads(baseline.read_text('utf8'))
    assert len(resources)==len(byasset)==len(previous['resources'])
    assert set(byasset)=={r['asset'] for r in previous['resources']}
    unchanged=0;changed=[]
    for old in previous['resources']:
        new=byasset[old['asset']]
        assert (old['kind'],old['archive'],old['source_sha256'])==(new['kind'],new['archive'],new['source_sha256'])
        kind=new['kind']
        if kind in ('text','audio-subtitles','initial-ui-labels','save-ui-labels','lua-display','credits'):
            identity=('ordinal','id','source') if kind=='text' else ('id','source')
            if kind=='credits':identity=('line','source')
            if kind=='lua-display':identity=('offset','bytes','source','lua_offset','lua_bytes')
            def original_records(resource):
                return [tuple(row[key] for key in identity) for row in resource['changes']]
            assert original_records(old)==original_records(new),(new['asset'],'original records')
        for field in ('appended_ids','preserved_lines','upgrade_cost_bounds','upgrade_core_layout',
                      'script_instructions_and_fig_offsets_unchanged','actions_unchanged'):
            assert old.get(field)==new.get(field),(new['asset'],field)
        if 'subtitle_layout' in old or 'subtitle_layout' in new:
            assert compared_layout(old,baseline.with_name('PrototypeZh.rcf'))==compared_layout(new,a.work/'package/PrototypeZh.rcf')
        if old['sha256']==new['sha256']:unchanged+=1
        else:
            assert kind in ('font','credits-font','text','audio-subtitles','initial-ui-labels','save-ui-labels','lua-display','credits')
            changed.append(new['asset'])
    counts={};retained=[];aliases={}
    words={
      'ui':set('Xbox PS MB XMB PROTOTYPE Prototype Publishing Activision Inc Alienware Corporation DNA BE Hz KNP Wolfenstein AE Enter Tab CONNECT UBISOFT Ubisoft Connect START'.split()),
      'subtitles':set('DX DNA AE'.split()),
      'audio':set('DNA AE YY'.split())}
    # Each of these cues spells the identifier in the source radio alphabet.
    # Restrict approval to the specific cue so a different line cannot pass by accident.
    radio_codes={
      '7559_mabcm_213':'AC','22094_alex_e08m02_312':'AES','11308_maoff_348':'AH',
      '22271_bwhqa_e08m03_046':'AOH','18702_susol_090':'AY','1903_bwmls_041':'BT',
      '17716_bwtra_073':'BW','17715_bwtra_072':'BW','11132_mahqa_160':'BZ',
      '21768_speci_e04m04_070':'COC','10408_mahqb_145':'DIC','17718_bwtra_075':'GI',
      '18701_susol_089':'H-I-V-E','7420_mabcm_088':'HFD','11878_nydisp_143':'JH',
      '19751_magsp_039':'LK','24013_bwhqb_e05m03_018':'LL','865_bwgsp_105':'NB',
      '7684_mabra_124':'NCV','20027_magsp_295':'QR','1943_bwmls_081':'TW',
      '1939_bwmls_077':'TW','19832_magsp_120':'VJ','9987_maf35_255':'WH',
      '10404_mahqb_141':'XJD','7351_mabcm_019':'YS','9811_maf35_099':'YX',
      '7367_mabcm_035':'YZ','19811_magsp_099':'ZB','19866_magsp_154':'TD',
      '22733_mahqb_e05m01_005':'DH IP'}
    controls=re.compile(r'%\d+:[A-Z][A-Z0-9_]*|\\[A-Za-z]+')
    for kind in ['ui','subtitles','audio']:
        rows,done,provenance=catalog.load(kind);assert len(rows)==len(done)
        aliases[kind]=0
        for i,row in enumerate(rows):
            zh=done[i];assert zh and '\0' not in zh
            assert sorted(controls.findall(row['text']))==sorted(controls.findall(zh)),(kind,i,'control sequence')
            remaining=set(re.findall(r'[A-Za-z]+(?:-[A-Za-z]+)*',controls.sub('',zh)))
            unexpected={w for w in remaining if len(w)>1 and w not in words[kind]}
            if kind=='audio':unexpected.difference_update(radio_codes.get(row['id'],'').split())
            assert not unexpected,(kind,i,unexpected)
            if remaining:retained.append(dict(kind=kind,ordinal=i,id=row['id'],tokens=sorted(remaining)))
            rendered=render_text(zh)
            assert not re.search(r'[\u3400-\u9fffA-Za-z.]·[\u3400-\u9fffA-Za-z]',rendered),(row['id'],'name separator would use a controller glyph')
            aliases[kind]+=rendered!=zh
            if kind=='ui':
                targets=[byasset[n] for n in (r'\art\hud\textbible_english.p3d.rz',r'\art\hud\fe_textbible.p3d.rz')]
                for target in targets:
                    actual=target['changes'][i]
                    assert actual['id']==row['id'] and actual['source']==row['text'] and actual['zh']==render_text(zh)
            else:
                target=byasset[row['asset']]
                matches=[c for c in target['changes'] if c['id']==row['id'] and c['source']==row['text'] and c['zh']==render_text(zh)]
                assert matches,(kind,i,row['id'])
        counts[kind]=dict(original_rows=len(rows),mapped_rows=len(done),missing_rows=0,
                         coverage='all rows matched to built resource changes')
    assert counts['audio']['original_rows']==scan['counts']['audio_subtitle_rows']==14318
    assert counts['ui']['original_rows']*2+counts['subtitles']['original_rows']==scan['counts']['holder_rows']
    reported=next(c for r in resources if r['kind']=='audio-subtitles' for c in r['changes'] if c['id']=='7915_mabhk_014')
    assert reported['source']=="Ready to engage. Let's get some!"
    assert reported['zh']=='准备接敌。上，给他们点颜色看看！'
    report=dict(passed=True,version=manifest['version'],archive_sha256=manifest['archive_sha256'],
        scan_files=scan['counts']['files'],scan_archives=len(scan['archives']),counts=counts,
        unique_catalog_rows=sum(c['original_rows'] for c in counts.values()),
        built_physical_text_rows=scan['counts']['holder_rows']+scan['counts']['audio_subtitle_rows'],
        reported_dialogue=reported,lua_direct_display_rows=manifest['lua_display_rows'],
        previous_version=previous['version'],previous_resources_unchanged=unchanged,changed_existing_resources=changed,
        name_dot_alias_rows=aliases,retained_latin_tokens=retained,
        retained_latin_policy='Real brands/company names, key names, scientific abbreviations, rated UI units, explicitly reviewed radio codes and call-sign letters.',
        scope='Subtitles, menus and prompts. Environment texture lettering unchanged by user instruction.',
        runtime_verified=False,game_executed=False,
        limit='Resource coverage is not proof that every gameplay branch, subtitle layout or pause-menu transition has been exercised.')
    (a.work/'coverage-validation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n','utf8')
    print(json.dumps({k:v for k,v in report.items() if k!='retained_latin_tokens'},ensure_ascii=False,indent=2))
if __name__=='__main__':main()
