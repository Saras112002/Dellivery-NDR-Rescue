import logging

from app.masking import has_tokens, looks_like_address, mask, unmask, unmask_details


def test_name_is_hidden_full_and_first_name():
    m = mask("Hi, this is Kavya Sharma. kavya here again", customer_name="Kavya Sharma")
    assert "Kavya" not in m.text and "kavya" not in m.text and "Sharma" not in m.text
    assert "<NAME_" in m.text
    assert unmask(m.text, m.tokens) == "Hi, this is Kavya Sharma. kavya here again"


def test_phone_numbers_in_common_formats():
    for phone in ["9167021521", "+91 9167021521", "+91-91670 21521", "09167021521", "91670 21521"]:
        m = mask(f"call me on {phone} please")
        assert m.text == "call me on <PHONE_1> please", phone
        assert m.tokens["<PHONE_1>"] == phone


def test_pincode_always_hidden_even_outside_an_address():
    m = mask("pincode is 400013")
    assert m.text == "pincode is <PIN_1>"
    m = mask("400013")
    assert m.text == "<PIN_1>"


def test_house_number_hidden_in_an_address():
    m = mask("Flat 12, Sunrise Apartments, near City Mall, 400013")
    assert m.text == "Flat <NUM_1>, Sunrise Apartments, near City Mall, <PIN_1>"
    assert unmask(m.text, m.tokens) == "Flat 12, Sunrise Apartments, near City Mall, 400013"


def test_address_context_from_the_conversation():
    # A bare "12" means nothing on its own, but we just asked for the address.
    assert mask("12, MG colony side").text != "12, MG colony side"
    assert mask("12 b", address_context=True).text == "<NUM_1> b"


def test_dates_and_times_stay_visible_outside_an_address():
    assert mask("deliver on 26th evening").text == "deliver on 26th evening"
    assert mask("kal 5 baje aana").text == "kal 5 baje aana"


def test_mistyped_pincode_in_an_address_becomes_a_pincode_token():
    m = mask("house 4, pincode 41102")
    assert m.text == "house <NUM_1>, pincode <PIN_1>"
    assert m.tokens["<PIN_1>"] == "41102"


def test_phone_is_not_mistaken_for_a_pincode():
    m = mask("my number 9167021521 and pin 560001")
    assert m.text == "my number <PHONE_1> and pin <PIN_1>"


def test_same_value_same_token():
    m = mask("400013 ... I said 400013")
    assert m.text == "<PIN_1> ... I said <PIN_1>"


def test_details_come_back_with_real_values():
    m = mask("Flat 12, Sunrise, near City Mall, 400013")
    details = {"line1": "Flat <NUM_1>, Sunrise", "landmark": "near City Mall", "pincode": "<PIN_1>", "day_offset": 1}
    assert unmask_details(details, m.tokens) == {"line1": "Flat 12, Sunrise", "landmark": "near City Mall",
                                                 "pincode": "400013", "day_offset": 1}


def test_invented_token_is_left_alone():
    assert unmask("<PIN_9>", {"<PIN_1>": "400013"}) == "<PIN_9>"
    assert has_tokens("<PIN_9>")


def test_hindi_and_tamil_address_words():
    assert looks_like_address("मकान नंबर 12, गली 4")
    assert looks_like_address("வீடு 12, காந்தி தெரு")
    assert mask("मकान 12, गली 4").text == "मकान <NUM_1>, गली <NUM_2>"


def test_masking_logs_nothing(caplog):
    caplog.set_level(logging.DEBUG)
    mask("Kavya, 9167021521, Flat 12, 400013", customer_name="Kavya")
    assert caplog.text == ""


def test_many_numbers_never_mask_inside_tokens():
    text = "flat " + " ".join(str(n) for n in range(1, 13))
    m = mask(text)
    assert m.text == "flat " + " ".join(f"<NUM_{n}>" for n in range(1, 13))
    assert unmask(m.text, m.tokens) == text
