from services.segmentation import deduplicate_chunk_segments


def segment(id, words, speaker='Speaker 1'):
    return {'id':id, 'start':words[0]['start'], 'end':words[-1]['end'], 'words':words,
            'text':' '.join(w['text'] for w in words), 'speaker_id':speaker}


def words(text, start):
    return [{'text':w,'start':start+i*.4,'end':start+(i+1)*.4} for i,w in enumerate(text.split())]


def test_repeated_chunk_context_is_removed_without_losing_the_new_tail():
    a=segment('a',words('Thank you very much',10))
    b=segment('b',words('Thank you very much Welcome everyone',10))
    result=deduplicate_chunk_segments([a,b])
    assert result[1]['text']=='Welcome everyone'
    assert result[1]['start']==11.6
    assert a['text']=='Thank you very much'


def test_exact_duplicate_removed_but_other_speaker_preserved():
    a=segment('a',words('Thank you very much',10))
    b={**a,'id':'b'}
    assert len(deduplicate_chunk_segments([a,b]))==1
    assert len(deduplicate_chunk_segments([a,{**b,'speaker_id':'Speaker 2'}]))==2


def test_repeated_phrase_at_different_time_is_not_a_duplicate():
    a=segment('a',words('Thank you very much',10))
    b=segment('b',words('Thank you very much',12))
    assert deduplicate_chunk_segments([a,b])==[a,b]


def test_fix_bounds_only_when_words_prove_speech_is_disjoint():
    a=segment('a',words('Good morning everyone',10))
    b=segment('b',words('Nice to meet you',12))
    a['end']=13
    result=deduplicate_chunk_segments([a,b])
    assert result[0]['end']==11.2
    assert a['end']==13
    c=segment('c',words('Other simultaneous words',10.5),'Speaker 2')
    assert deduplicate_chunk_segments([a,c])==[a,c]


def test_out_of_order_stitched_word_cannot_invert_or_delete_a_line():
    a=segment('a',words('You are so young',10))
    a['end']=12.2
    a['words'].append({'text':'Earlier?','start':8,'end':9})
    b=segment('b',words('How old are you',12))
    result=deduplicate_chunk_segments([a,b])
    assert len(result)==2
    assert result[0]['start']==10
    assert result[0]['end']==11.6


def test_chunk_dedup_preserves_unique_words_between_matching_context():
    earlier = segment('a', words('I think it works', 10))
    later = segment('b', words('I think this works now', 10))
    result = deduplicate_chunk_segments([earlier, later])
    assert result[1]['text'] == 'I think this works now'


def test_chunk_dedup_does_not_discard_unmatched_tail_after_a_confirmed_prefix():
    earlier = segment('a', words('I think it might work', 10))
    later = segment('b', words('I think it works now', 10))
    result = deduplicate_chunk_segments([earlier, later])
    assert result[1]['text'] == 'works now'
    assert result[1]['start'] == later['words'][3]['start']


def test_previous_word_cannot_match_multiple_incoming_words():
    old = segment("old", words("we are here", 0))
    incoming = words("we are here here welcome", 0)
    incoming[3].update(start=0.95, end=1.35)
    result = deduplicate_chunk_segments([old, segment("new", incoming)])
    assert result[-1]["text"] == "here welcome"


def test_prior_words_are_matched_chronologically_not_by_cue_insertion_order():
    prior = words('B C D', 10.4)
    prior.append({'text': 'A', 'start': 10.0, 'end': 10.4})
    old = {**segment('old', prior), 'start': 10.0, 'end': 11.6}
    new = segment('new', words('A B C D Welcome', 10))
    result = deduplicate_chunk_segments([old, new])
    assert result[-1]['text'] == 'Welcome'


def test_prior_window_covers_all_incoming_words_when_they_are_out_of_order():
    old = segment('old', words('one two three', 10))
    incoming = words('one two three', 10) + [
        {'text': 'late', 'start': 13.0, 'end': 13.4},
        {'text': 'early', 'start': 8.0, 'end': 8.4},
    ]
    result = deduplicate_chunk_segments([old, segment('new', incoming)])
    assert result[-1]['text'] == 'late early'
    assert (result[-1]['start'], result[-1]['end']) == (8.0, 13.4)


def test_trimmed_cue_bounds_stay_ordered_when_remaining_words_are_out_of_order():
    old = segment('old', words('one two three', 10))
    incoming = words('one two three', 10) + [
        {'text': 'late', 'start': 13.0, 'end': 13.4},
        {'text': 'early', 'start': 12.0, 'end': 12.4},
    ]
    result = deduplicate_chunk_segments([old, segment('new', incoming)])
    assert result[-1]['start'] == 12.0
    assert result[-1]['end'] == 13.4


def test_trimmed_cue_in_an_unspaced_script_gets_no_spaces():
    # Chinese is written without spaces; the kept tail is what the dub speaks.
    context = '\u4eca\u5929 \u5929\u6c14 \u5f88\u597d'
    old = segment('old', words(context, 10))
    new = segment('new', words(context + ' \u6211\u4eec \u51fa\u53bb \u73a9 iPhone', 10))
    result = deduplicate_chunk_segments([old, new])
    assert result[-1]['text'] == '\u6211\u4eec\u51fa\u53bb\u73a9 iPhone'
    assert result[-1]['text_original'] == result[-1]['text']
