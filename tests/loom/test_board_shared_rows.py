"""Real board writers must own their overlays; the retained base is read-only."""
import copy
import pytest
from brr.loom.runtime import board, drafts
from test_board_parts import parts  # noqa: F401
from test_board_parts import test_internal_assignment_ships_as_work_without_a_person_call as assignment
from test_board_parts import test_unowned_work_and_live_parks_reach_the_thread_part as parks


class ReadOnly(dict):
    def deny(self, *a, **k):
        raise AssertionError('write to shared base')
    __setitem__ = __delitem__ = clear = pop = popitem = setdefault = update = __ior__ = deny
    def __deepcopy__(self, memo):
        return {copy.deepcopy(k, memo): copy.deepcopy(v, memo) for k, v in self.items()}


def freeze(value):
    if isinstance(value, dict):
        return ReadOnly({k: freeze(v) for k, v in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(freeze(v) for v in value)
    return value


def test_real_compute_wish_writers_do_not_write_shared_base(parts, monkeypatch):
    original = board._letter_base
    bases = []
    def readonly(*a, **k):
        result = freeze(original(*a, **k))
        bases.append(copy.deepcopy(result))
        return result
    monkeypatch.setattr(board, '_letter_base', readonly)
    assignment(parts)
    parks(parts)
    assert bases


def test_internal_overlays_share_only_unwritten_letters(monkeypatch):
    base = freeze(([{'id': 'typed', 'nested': {'v': 1}}, {'id': 'quiet'}], [{'wish': 'w'}]))
    monkeypatch.setattr(board, '_letter_base', lambda *a: base)
    monkeypatch.setattr(board, 'letter_files', lambda *a: {'typed': [{'sha': 'abc'}]})
    rows, wishes = board._board_letters([], {'typed': 'ada'})
    assert rows[0] is not base[0][0]
    assert rows[1] is base[0][1]
    assert wishes[0] is base[1][0]
    assert rows[0]['typed_by'] == 'ada' and rows[0]['blobs'] == [{'sha': 'abc'}]
    assert 'typed_by' not in base[0][0] and 'blobs' not in base[0][0]
    with pytest.raises(AssertionError, match='shared base'):
        base[0][0]['bad'] = True


def test_public_reader_keeps_owned_nested_dictionaries(monkeypatch):
    base = freeze(([{'id': 'one', 'nested': {'v': 1}}], [{'wish': 'w', 'nested': {'v': 1}}]))
    monkeypatch.setattr(board, '_letter_base', lambda *a: base)
    monkeypatch.setattr(board, 'letter_files', lambda *a: {})
    rows, wishes = board.letters_of([])
    rows[0]['nested']['v'] = 2
    wishes[0]['nested']['v'] = 2
    assert base[0][0]['nested']['v'] == base[1][0]['nested']['v'] == 1


def test_draft_writer_copies_shared_letter(monkeypatch):
    base = ReadOnly(id='sent')
    letters = [base]
    monkeypatch.setattr(drafts, '_project', lambda *a: ([], {'draft': 'sent'}, {'draft': [{'body': 'review'}]}))
    drafts.board_drafts([], 'ada', letters)
    assert letters[0]['draft_comments'] == [{'body': 'review'}]
    assert letters[0] is not base and 'draft_comments' not in base
