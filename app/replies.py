"""Every fixed message the bot sends, in English, Hinglish, Hindi and Tamil (decisions B3, G8).

Rule-driven messages (opening, questions, read-backs, confirmations) always come from here,
never from the language model, so what we tell a customer about their delivery is exact.
NOTE: the Hindi and Tamil wording should be checked by a native speaker before go-live.
"""
from datetime import date

from app.config import settings

LANGS = ("en", "hinglish", "hi", "ta")

SLOT_NAMES = {
    "en": {"morning": "morning", "afternoon": "afternoon", "evening": "evening"},
    "hinglish": {"morning": "subah", "afternoon": "dopahar", "evening": "shaam"},
    "hi": {"morning": "सुबह", "afternoon": "दोपहर", "evening": "शाम"},
    "ta": {"morning": "காலை", "afternoon": "மதியம்", "evening": "மாலை"},
}
WEEKDAYS = {
    "en": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
    "hinglish": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
    "hi": ["सोमवार", "मंगलवार", "बुधवार", "गुरुवार", "शुक्रवार", "शनिवार", "रविवार"],
    "ta": ["திங்கள்", "செவ்வாய்", "புதன்", "வியாழன்", "வெள்ளி", "சனி", "ஞாயிறு"],
}
MONTHS = {
    "en": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
    "hinglish": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
    "hi": ["जनवरी", "फ़रवरी", "मार्च", "अप्रैल", "मई", "जून", "जुलाई", "अगस्त", "सितंबर", "अक्टूबर", "नवंबर", "दिसंबर"],
    "ta": ["ஜனவரி", "பிப்ரவரி", "மார்ச்", "ஏப்ரல்", "மே", "ஜூன்", "ஜூலை", "ஆகஸ்ட்", "செப்டம்பர்", "அக்டோபர்",
           "நவம்பர்", "டிசம்பர்"],
}
ADDRESS_PARTS = {
    "en": {"line1": "house or flat number with the street", "landmark": "a nearby landmark", "pincode": "6-digit pincode"},
    "hinglish": {"line1": "ghar/flat number aur gali", "landmark": "paas ka koi landmark", "pincode": "6 digit pincode"},
    "hi": {"line1": "मकान/फ्लैट नंबर और गली", "landmark": "पास का कोई लैंडमार्क", "pincode": "6 अंकों का पिनकोड"},
    "ta": {"line1": "வீடு/பிளாட் எண் மற்றும் தெரு", "landmark": "அருகிலுள்ள அடையாளம்", "pincode": "6 இலக்க பின்கோடு"},
}

TEXT = {
    # --- Openings, one per NDR reason ---
    "opening_CUSTOMER_NOT_REACHABLE": {
        "en": "Hi {name}, this is Dellivery. We tried to deliver your {brand} order but couldn't reach you. When should we come again? We can deliver on {options}, in the {slots}.",
        "hinglish": "Hi {name}, Dellivery se baat kar rahe hain. Aapka {brand} order deliver karne aaye the par aapse contact nahi ho paya. Dobara kab aayein? Hum {options} ko {slots} aa sakte hain.",
        "hi": "नमस्ते {name}, हम Dellivery से हैं। हम आपका {brand} ऑर्डर देने आए थे, पर आपसे संपर्क नहीं हो पाया। हम दोबारा कब आएँ? हम {options} को {slots} आ सकते हैं।",
        "ta": "வணக்கம் {name}, நாங்கள் Dellivery. உங்கள் {brand} ஆர்டரை டெலிவரி செய்ய வந்தோம், ஆனால் உங்களைத் தொடர்பு கொள்ள முடியவில்லை. மீண்டும் எப்போது வரலாம்? {options} அன்று {slots} வர முடியும்.",
    },
    "opening_ADDRESS_ISSUE": {
        "en": "Hi {name}, this is Dellivery. Our courier couldn't find your address for your {brand} order. Please send your house or flat number with the street, a nearby landmark, and the 6-digit pincode.",
        "hinglish": "Hi {name}, Dellivery se baat kar rahe hain. Aapke {brand} order ke liye courier ko aapka address nahi mila. Please apna ghar/flat number aur gali, paas ka koi landmark, aur 6 digit pincode bhejiye.",
        "hi": "नमस्ते {name}, हम Dellivery से हैं। आपके {brand} ऑर्डर के लिए कूरियर को आपका पता नहीं मिला। कृपया अपना मकान/फ्लैट नंबर और गली, पास का कोई लैंडमार्क और 6 अंकों का पिनकोड भेजें।",
        "ta": "வணக்கம் {name}, நாங்கள் Dellivery. உங்கள் {brand} ஆர்டருக்கு எங்கள் கூரியரால் உங்கள் முகவரியைக் கண்டுபிடிக்க முடியவில்லை. உங்கள் வீடு/பிளாட் எண் மற்றும் தெரு, அருகிலுள்ள அடையாளம், 6 இலக்க பின்கோடு அனுப்பவும்.",
    },
    "opening_FUTURE_DELIVERY_REQUESTED": {
        "en": "Hi {name}, this is Dellivery. You asked us to deliver your {brand} order later. Which day and time suits you? We can deliver on {options}, in the {slots}.",
        "hinglish": "Hi {name}, Dellivery se baat kar rahe hain. Aapne {brand} order baad mein deliver karne ko kaha tha. Kaunsa din aur time theek rahega? Hum {options} ko {slots} aa sakte hain.",
        "hi": "नमस्ते {name}, हम Dellivery से हैं। आपने अपना {brand} ऑर्डर बाद में देने को कहा था। कौन सा दिन और समय ठीक रहेगा? हम {options} को {slots} आ सकते हैं।",
        "ta": "வணக்கம் {name}, நாங்கள் Dellivery. உங்கள் {brand} ஆர்டரை பின்னர் டெலிவரி செய்யச் சொன்னீர்கள். எந்த நாள், எந்த நேரம் வசதி? {options} அன்று {slots} வர முடியும்.",
    },
    "opening_CUSTOMER_REFUSED": {
        "en": "Hi {name}, this is Dellivery. Our courier noted that your {brand} order was not accepted. Would you like us to try delivering again, or should we return it to {brand}?",
        "hinglish": "Hi {name}, Dellivery se baat kar rahe hain. Courier ne bataya ki aapka {brand} order accept nahi hua. Kya hum dobara deliver karein, ya ise {brand} ko wapas bhej dein?",
        "hi": "नमस्ते {name}, हम Dellivery से हैं। कूरियर ने बताया कि आपका {brand} ऑर्डर स्वीकार नहीं किया गया। क्या हम दोबारा डिलीवरी करें, या इसे {brand} को वापस भेज दें?",
        "ta": "வணக்கம் {name}, நாங்கள் Dellivery. உங்கள் {brand} ஆர்டர் ஏற்கப்படவில்லை என்று கூரியர் தெரிவித்தார். மீண்டும் டெலிவரி செய்யவா, அல்லது {brand}-க்கு திருப்பி அனுப்பவா?",
    },
    "opening_COD_NOT_READY": {
        "en": "Hi {name}, this is Dellivery. The cash payment of Rs {amount} for your {brand} order wasn't ready. We can come again on {options}, or you can pay online instead. What would you prefer?",
        "hinglish": "Hi {name}, Dellivery se baat kar rahe hain. Aapke {brand} order ke Rs {amount} cash ready nahi the. Hum {options} ko dobara aa sakte hain, ya aap online pay kar sakte hain. Aap kya chahenge?",
        "hi": "नमस्ते {name}, हम Dellivery से हैं। आपके {brand} ऑर्डर के Rs {amount} नकद तैयार नहीं थे। हम {options} को दोबारा आ सकते हैं, या आप ऑनलाइन भुगतान कर सकते हैं। आप क्या चाहेंगे?",
        "ta": "வணக்கம் {name}, நாங்கள் Dellivery. உங்கள் {brand} ஆர்டருக்கான Rs {amount} பணம் தயாராக இல்லை. {options} அன்று மீண்டும் வரலாம், அல்லது ஆன்லைனில் செலுத்தலாம். எது வேண்டும்?",
    },
    # Cash not ready, for a brand that does not allow the switch to prepaid (G13): no online offer.
    "opening_COD_NOT_READY_cash_only": {
        "en": "Hi {name}, this is Dellivery. The cash payment of Rs {amount} for your {brand} order wasn't ready. We can come again on {options}. Which day suits you?",
        "hinglish": "Hi {name}, Dellivery se baat kar rahe hain. Aapke {brand} order ke Rs {amount} cash ready nahi the. Hum {options} ko dobara aa sakte hain. Kaunsa din theek rahega?",
        "hi": "नमस्ते {name}, हम Dellivery से हैं। आपके {brand} ऑर्डर के Rs {amount} नकद तैयार नहीं थे। हम {options} को दोबारा आ सकते हैं। कौन सा दिन ठीक रहेगा?",
        "ta": "வணக்கம் {name}, நாங்கள் Dellivery. உங்கள் {brand} ஆர்டருக்கான Rs {amount} பணம் தயாராக இல்லை. {options} அன்று மீண்டும் வரலாம். எந்த நாள் வசதி?",
    },
    # --- Brand rules (G13) ---
    "prepaid_not_allowed": {
        "en": "Sorry, {brand} orders can't be switched to online payment. We can come again on {options} and you can pay in cash then, or we can return the parcel to {brand}. What would you prefer?",
        "hinglish": "Sorry, {brand} orders ko online payment mein switch nahi kar sakte. Hum {options} ko dobara aa sakte hain aur aap tab cash de sakte hain, ya parcel {brand} ko wapas bhej sakte hain. Aap kya chahenge?",
        "hi": "माफ़ कीजिए, {brand} के ऑर्डर का भुगतान ऑनलाइन में नहीं बदला जा सकता। हम {options} को दोबारा आ सकते हैं और आप तब नकद दे सकते हैं, या पार्सल {brand} को वापस भेज सकते हैं। आप क्या चाहेंगे?",
        "ta": "மன்னிக்கவும், {brand} ஆர்டர்களை ஆன்லைன் கட்டணத்திற்கு மாற்ற முடியாது. {options} அன்று மீண்டும் வந்து பணமாகப் பெறலாம், அல்லது பார்சலை {brand}-க்கு திருப்பி அனுப்பலாம். எது வேண்டும்?",
    },
    "slot_not_offered": {
        "en": "Sorry, {brand} deliveries come only in the {slots}. Which suits you?",
        "hinglish": "Sorry, {brand} ki delivery sirf {slots} mein hoti hai. Kaunsa time theek rahega?",
        "hi": "माफ़ कीजिए, {brand} की डिलीवरी सिर्फ़ {slots} में होती है। कौन सा समय ठीक रहेगा?",
        "ta": "மன்னிக்கவும், {brand} டெலிவரி {slots} நேரத்தில் மட்டுமே. எந்த நேரம் வசதி?",
    },
    # --- Questions while collecting details ---
    "ask_day": {
        "en": "Which day suits you? We can deliver on {options}.",
        "hinglish": "Kaunsa din theek rahega? Hum {options} ko aa sakte hain.",
        "hi": "कौन सा दिन ठीक रहेगा? हम {options} को आ सकते हैं।",
        "ta": "எந்த நாள் வசதி? {options} அன்று வர முடியும்.",
    },
    "ask_slot": {
        "en": "What time on {date}: {slots}?",
        "hinglish": "{date} ko kis time: {slots}?",
        "hi": "{date} को किस समय: {slots}?",
        "ta": "{date} அன்று எந்த நேரம்: {slots}?",
    },
    "slot_started": {
        "en": "Sorry, the {slot} slot on {date} has already started. We can come that day in the {slots}, or on {options}.",
        "hinglish": "Sorry, {date} ka {slot} ka time shuru ho chuka hai. Us din {slots} aa sakte hain, ya {options} ko.",
        "hi": "माफ़ कीजिए, {date} को {slot} का समय शुरू हो चुका है। उस दिन {slots} आ सकते हैं, या {options} को।",
        "ta": "மன்னிக்கவும், {date} {slot} நேரம் ஏற்கனவே தொடங்கிவிட்டது. அன்று {slots} வரலாம், அல்லது {options} அன்று.",
    },
    "offer_dates_sunday": {
        "en": "Sorry, we don't deliver on Sundays. We can come on {options}. Which suits you?",
        "hinglish": "Sorry, Sunday ko delivery nahi hoti. Hum {options} ko aa sakte hain. Kaunsa din theek hai?",
        "hi": "माफ़ कीजिए, रविवार को डिलीवरी नहीं होती। हम {options} को आ सकते हैं। कौन सा दिन ठीक है?",
        "ta": "மன்னிக்கவும், ஞாயிறு அன்று டெலிவரி இல்லை. {options} அன்று வர முடியும். எது வசதி?",
    },
    "offer_dates_range": {
        "en": "Sorry, we can only deliver within the next few days: {options}. Which suits you?",
        "hinglish": "Sorry, hum sirf agle kuch dinon mein deliver kar sakte hain: {options}. Kaunsa din theek hai?",
        "hi": "माफ़ कीजिए, हम सिर्फ़ अगले कुछ दिनों में डिलीवरी कर सकते हैं: {options}। कौन सा दिन ठीक है?",
        "ta": "மன்னிக்கவும், அடுத்த சில நாட்களில் மட்டுமே டெலிவரி செய்ய முடியும்: {options}. எது வசதி?",
    },
    "offer_dates_today_closed": {
        "en": "Sorry, today's delivery slots are over. We can come on {options}. Which suits you?",
        "hinglish": "Sorry, aaj ke delivery slots khatam ho gaye hain. Hum {options} ko aa sakte hain. Kaunsa din theek hai?",
        "hi": "माफ़ कीजिए, आज के डिलीवरी के समय ख़त्म हो गए हैं। हम {options} को आ सकते हैं। कौन सा दिन ठीक है?",
        "ta": "மன்னிக்கவும், இன்றைய டெலிவரி நேரங்கள் முடிந்துவிட்டன. {options} அன்று வர முடியும். எது வசதி?",
    },
    "ask_address_missing": {
        "en": "Thanks. I still need your {missing}.",
        "hinglish": "Thanks. Mujhe abhi aapka {missing} chahiye.",
        "hi": "धन्यवाद। मुझे अभी आपका {missing} चाहिए।",
        "ta": "நன்றி. உங்கள் {missing} இன்னும் தேவை.",
    },
    "pincode_invalid": {
        "en": "That pincode doesn't look right. Please send your 6-digit pincode.",
        "hinglish": "Yeh pincode sahi nahi lag raha. Please apna 6 digit pincode bhejiye.",
        "hi": "यह पिनकोड सही नहीं लग रहा। कृपया अपना 6 अंकों का पिनकोड भेजें।",
        "ta": "இந்த பின்கோடு சரியாகத் தெரியவில்லை. உங்கள் 6 இலக்க பின்கோடு அனுப்பவும்.",
    },
    "pincode_unserviceable_retry": {
        "en": "Sorry, we don't deliver to that pincode yet. Could you check it and send the correct 6-digit pincode?",
        "hinglish": "Sorry, us pincode par abhi delivery nahi hoti. Please check karke sahi 6 digit pincode bhejiye.",
        "hi": "माफ़ कीजिए, उस पिनकोड पर अभी डिलीवरी नहीं होती। कृपया जाँच कर सही 6 अंकों का पिनकोड भेजें।",
        "ta": "மன்னிக்கவும், அந்த பின்கோடுக்கு இப்போது டெலிவரி இல்லை. சரிபார்த்து சரியான 6 இலக்க பின்கோடை அனுப்புங்கள்.",
    },
    "pincode_unserviceable": {
        "en": "Sorry, we don't deliver to that pincode yet. I've passed this to our team and they will contact you. You can also reach {ops_contact}.",
        "hinglish": "Sorry, us pincode par abhi delivery nahi hoti. Maine yeh hamari team ko bhej diya hai, woh aapse contact karenge. Aap {ops_contact} se bhi baat kar sakte hain.",
        "hi": "माफ़ कीजिए, उस पिनकोड पर अभी डिलीवरी नहीं होती। मैंने यह हमारी टीम को भेज दिया है, वे आपसे संपर्क करेंगे। आप {ops_contact} से भी बात कर सकते हैं।",
        "ta": "மன்னிக்கவும், அந்த பின்கோடுக்கு இப்போது டெலிவரி இல்லை. இதை எங்கள் குழுவுக்கு அனுப்பியுள்ளேன், அவர்கள் உங்களைத் தொடர்பு கொள்வார்கள். {ops_contact} மூலமும் தொடர்பு கொள்ளலாம்.",
    },
    # One message that is both the gentle check and the read-back (G4): a yes returns the parcel.
    "rto_check": {
        "en": "Just to check: this {brand} order was booked in your name for delivery in {city}. Should we return it to {brand} and not deliver it? Reply YES to confirm the return, or tell me a day if you'd like it delivered instead.",
        "hinglish": "Bas confirm karna tha: yeh {brand} order aapke naam par {city} mein delivery ke liye book hua tha. Kya hum ise {brand} ko wapas bhej dein aur deliver na karein? Wapas bhejne ke liye YES/haan likhiye, ya delivery chahiye toh koi din bataiye.",
        "hi": "बस पक्का करना था: यह {brand} ऑर्डर आपके नाम पर {city} में डिलीवरी के लिए बुक हुआ था। क्या हम इसे {brand} को वापस भेज दें और डिलीवर न करें? वापस भेजने के लिए हाँ लिखें, या डिलीवरी चाहिए तो कोई दिन बताएँ।",
        "ta": "ஒரு சரிபார்ப்பு: இந்த {brand} ஆர்டர் உங்கள் பெயரில் {city}-ல் டெலிவரிக்கு பதிவு செய்யப்பட்டது. இதை {brand}-க்கு திருப்பி அனுப்பி, டெலிவரி செய்யாமல் இருக்கவா? திருப்பி அனுப்ப ஆம் என்று பதில் அனுப்புங்கள், அல்லது டெலிவரி வேண்டுமென்றால் ஒரு நாளைச் சொல்லுங்கள்.",
    },
    # --- Read-backs: what will be written, exactly ---
    "readback_reattempt": {
        "en": "To confirm: we'll deliver on {date} in the {slot}. Reply YES to confirm, or tell me what to change.",
        "hinglish": "Confirm kar dijiye: hum {date} ko {slot} deliver karenge. Confirm karne ke liye YES/haan likhiye, ya bataiye kya badalna hai.",
        "hi": "पक्का कर दीजिए: हम {date} को {slot} में डिलीवरी करेंगे। पक्का करने के लिए हाँ लिखें, या बताएँ क्या बदलना है।",
        "ta": "உறுதிப்படுத்துங்கள்: {date} அன்று {slot} டெலிவரி செய்வோம். உறுதி செய்ய ஆம் என்று பதில் அனுப்புங்கள், அல்லது என்ன மாற்ற வேண்டும் என்று சொல்லுங்கள்.",
    },
    "readback_address": {
        "en": "To confirm the new address: {line1}, {landmark}, {city} {pincode}. Reply YES to confirm, or tell me what to change.",
        "hinglish": "Naya address confirm kar dijiye: {line1}, {landmark}, {city} {pincode}. Confirm karne ke liye YES/haan likhiye, ya bataiye kya badalna hai.",
        "hi": "नया पता पक्का कर दीजिए: {line1}, {landmark}, {city} {pincode}। पक्का करने के लिए हाँ लिखें, या बताएँ क्या बदलना है।",
        "ta": "புதிய முகவரியை உறுதிப்படுத்துங்கள்: {line1}, {landmark}, {city} {pincode}. உறுதி செய்ய ஆம் என்று பதில் அனுப்புங்கள், அல்லது என்ன மாற்ற வேண்டும் என்று சொல்லுங்கள்.",
    },
    "readback_prepaid": {
        "en": "To confirm: you'll pay Rs {amount} online instead of cash, and we'll send you a payment link. Reply YES to confirm.",
        "hinglish": "Confirm kar dijiye: aap Rs {amount} cash ki jagah online pay karenge, hum aapko payment link bhejenge. Confirm karne ke liye YES/haan likhiye.",
        "hi": "पक्का कर दीजिए: आप Rs {amount} नकद की जगह ऑनलाइन देंगे, हम आपको भुगतान लिंक भेजेंगे। पक्का करने के लिए हाँ लिखें।",
        "ta": "உறுதிப்படுத்துங்கள்: Rs {amount} பணமாக இல்லாமல் ஆன்லைனில் செலுத்துவீர்கள், உங்களுக்கு கட்டண இணைப்பு அனுப்புவோம். உறுதி செய்ய ஆம் என்று பதில் அனுப்புங்கள்.",
    },
    "unclear_confirm": {
        "en": "Sorry, I didn't catch that. Please reply YES to confirm, or tell me what to change.",
        "hinglish": "Sorry, samajh nahi aaya. Confirm karne ke liye YES/haan likhiye, ya bataiye kya badalna hai.",
        "hi": "माफ़ कीजिए, समझ नहीं आया। पक्का करने के लिए हाँ लिखें, या बताएँ क्या बदलना है।",
        "ta": "மன்னிக்கவும், புரியவில்லை. உறுதி செய்ய ஆம் என்று பதில் அனுப்புங்கள், அல்லது என்ன மாற்ற வேண்டும் என்று சொல்லுங்கள்.",
    },
    "confirm_no": {
        "en": "No problem. What would you like instead?",
        "hinglish": "Koi baat nahi. Aap kya chahenge?",
        "hi": "कोई बात नहीं। आप क्या चाहेंगे?",
        "ta": "பரவாயில்லை. உங்களுக்கு என்ன வேண்டும்?",
    },
    # --- After a confirmed write ---
    "done_reattempt": {
        "en": "Done! Your delivery is booked for {date} in the {slot}.",
        "hinglish": "Ho gaya! Aapki delivery {date} ko {slot} book ho gayi hai.",
        "hi": "हो गया! आपकी डिलीवरी {date} को {slot} में बुक हो गई है।",
        "ta": "முடிந்தது! உங்கள் டெலிவரி {date} அன்று {slot} பதிவு செய்யப்பட்டது.",
    },
    "done_address": {
        "en": "Done! Your address is updated. If you'd like a specific delivery day, just tell me.",
        "hinglish": "Ho gaya! Aapka address update ho gaya hai. Agar koi khaas din chahiye toh bata dijiye.",
        "hi": "हो गया! आपका पता अपडेट हो गया है। अगर कोई ख़ास दिन चाहिए तो बता दीजिए।",
        "ta": "முடிந்தது! உங்கள் முகவரி புதுப்பிக்கப்பட்டது. குறிப்பிட்ட நாள் வேண்டுமென்றால் சொல்லுங்கள்.",
    },
    "done_prepaid": {
        "en": "Done! A payment link is on its way to you. If you'd like a specific delivery day, just tell me.",
        "hinglish": "Ho gaya! Payment link aapko bhej diya gaya hai. Agar koi khaas din chahiye toh bata dijiye.",
        "hi": "हो गया! भुगतान लिंक आपको भेज दिया गया है। अगर कोई ख़ास दिन चाहिए तो बता दीजिए।",
        "ta": "முடிந்தது! கட்டண இணைப்பு உங்களுக்கு அனுப்பப்படுகிறது. குறிப்பிட்ட நாள் வேண்டுமென்றால் சொல்லுங்கள்.",
    },
    "done_rto": {
        "en": "Done. The parcel will be returned to {brand}.",
        "hinglish": "Ho gaya. Parcel {brand} ko wapas bhej diya jayega.",
        "hi": "हो गया। पार्सल {brand} को वापस भेज दिया जाएगा।",
        "ta": "முடிந்தது. பார்சல் {brand}-க்கு திருப்பி அனுப்பப்படும்.",
    },
    # --- Endings and hand-overs ---
    "stop_confirm": {
        "en": "Understood. You won't receive any more messages about this delivery. For help, contact {ops_contact}.",
        "hinglish": "Samajh gaye. Is delivery ke baare mein aapko ab koi message nahi aayega. Madad ke liye {ops_contact} se baat karein.",
        "hi": "समझ गए। इस डिलीवरी के बारे में आपको अब कोई संदेश नहीं आएगा। मदद के लिए {ops_contact} से संपर्क करें।",
        "ta": "புரிந்தது. இந்த டெலிவரி பற்றி இனி உங்களுக்கு செய்திகள் வராது. உதவிக்கு {ops_contact} தொடர்பு கொள்ளவும்.",
    },
    "abuse_close": {
        "en": "I'm sorry for the trouble. I'll close this chat now. If you need help, please contact {ops_contact}.",
        "hinglish": "Takleef ke liye maafi chahte hain. Main yeh chat band kar raha hoon. Madad chahiye toh {ops_contact} se baat karein.",
        "hi": "परेशानी के लिए माफ़ी चाहते हैं। मैं यह बातचीत बंद कर रहा हूँ। मदद चाहिए तो {ops_contact} से संपर्क करें।",
        "ta": "சிரமத்திற்கு மன்னிக்கவும். இந்த உரையாடலை இப்போது முடிக்கிறேன். உதவி தேவைப்பட்டால் {ops_contact} தொடர்பு கொள்ளவும்.",
    },
    "no_promise": {
        "en": "I'm sorry, I can't offer refunds, discounts or free delivery. I can arrange another delivery attempt, or return the parcel to {brand}. Which would you like?",
        "hinglish": "Sorry, main refund, discount ya free delivery offer nahi kar sakta. Main dobara delivery arrange kar sakta hoon, ya parcel {brand} ko wapas bhej sakta hoon. Aap kya chahenge?",
        "hi": "माफ़ कीजिए, मैं पैसे वापसी, छूट या मुफ़्त डिलीवरी नहीं दे सकता। मैं दोबारा डिलीवरी करवा सकता हूँ, या पार्सल {brand} को वापस भेज सकता हूँ। आप क्या चाहेंगे?",
        "ta": "மன்னிக்கவும், பணத்தைத் திருப்பித் தருவது, விலைக் குறைப்பு அல்லது கட்டணமில்லா டெலிவரி வழங்க முடியாது. மீண்டும் டெலிவரி ஏற்பாடு செய்யலாம், அல்லது பார்சலை {brand}-க்கு திருப்பி அனுப்பலாம். எது வேண்டும்?",
    },
    "redirect": {
        "en": "I can only help with your {brand} delivery here. When should we deliver it?",
        "hinglish": "Main yahan sirf aapki {brand} delivery mein madad kar sakta hoon. Ise kab deliver karein?",
        "hi": "मैं यहाँ सिर्फ़ आपकी {brand} डिलीवरी में मदद कर सकता हूँ। इसे कब डिलीवर करें?",
        "ta": "இங்கே உங்கள் {brand} டெலிவரிக்கு மட்டுமே உதவ முடியும். எப்போது டெலிவரி செய்யலாம்?",
    },
    "final_blocked": {
        "en": "Your earlier request is already done, so I can't change it here. I've passed your new request to our team; they will contact you.",
        "hinglish": "Aapki pehli request already ho chuki hai, isliye main yahan badal nahi sakta. Maine aapki nayi request hamari team ko bhej di hai, woh aapse contact karenge.",
        "hi": "आपका पिछला अनुरोध पहले ही पूरा हो चुका है, इसलिए मैं इसे यहाँ नहीं बदल सकता। मैंने आपका नया अनुरोध हमारी टीम को भेज दिया है, वे आपसे संपर्क करेंगे।",
        "ta": "உங்கள் முந்தைய கோரிக்கை ஏற்கனவே முடிந்துவிட்டது, அதனால் இங்கே மாற்ற முடியாது. உங்கள் புதிய கோரிக்கையை எங்கள் குழுவுக்கு அனுப்பியுள்ளேன், அவர்கள் தொடர்பு கொள்வார்கள்.",
    },
    "after_final": {
        "en": "Your request is already recorded. If you need anything else, please contact {ops_contact}.",
        "hinglish": "Aapki request record ho chuki hai. Aur kuch chahiye toh {ops_contact} se baat karein.",
        "hi": "आपका अनुरोध दर्ज हो चुका है। और कुछ चाहिए तो {ops_contact} से संपर्क करें।",
        "ta": "உங்கள் கோரிக்கை ஏற்கனவே பதிவு செய்யப்பட்டது. வேறு ஏதாவது தேவைப்பட்டால் {ops_contact} தொடர்பு கொள்ளவும்.",
    },
    "team_will_reply": {
        "en": "Thanks for your message. A member of our team will reply to you here shortly.",
        "hinglish": "Aapke message ke liye shukriya. Hamari team ka koi member jaldi yahan reply karega.",
        "hi": "आपके संदेश के लिए धन्यवाद। हमारी टीम का कोई सदस्य जल्द ही यहाँ जवाब देगा।",
        "ta": "உங்கள் செய்திக்கு நன்றி. எங்கள் குழுவைச் சேர்ந்த ஒருவர் விரைவில் இங்கே பதில் அளிப்பார்.",
    },
    "write_unconfirmed": {
        "en": "Thank you. We've noted your request, and our team will confirm it shortly.",
        "hinglish": "Shukriya. Aapki request note kar li gayi hai, hamari team jaldi confirm karegi.",
        "hi": "धन्यवाद। आपका अनुरोध दर्ज कर लिया गया है, हमारी टीम जल्दी पक्का करेगी।",
        "ta": "நன்றி. உங்கள் கோரிக்கை குறித்துக் கொள்ளப்பட்டது, எங்கள் குழு விரைவில் உறுதிப்படுத்தும்.",
    },
    "reminder": {
        "en": "Just checking in about your {brand} delivery. When should we deliver it? You can reply here any time.",
        "hinglish": "Aapki {brand} delivery ke baare mein yaad dila rahe the. Kab deliver karein? Aap yahan kabhi bhi reply kar sakte hain.",
        "hi": "आपकी {brand} डिलीवरी के बारे में याद दिला रहे थे। कब डिलीवर करें? आप यहाँ कभी भी जवाब दे सकते हैं।",
        "ta": "உங்கள் {brand} டெலிவரி பற்றி நினைவூட்டுகிறோம். எப்போது டெலிவரி செய்யலாம்? இங்கே எப்போது வேண்டுமானாலும் பதில் அனுப்பலாம்.",
    },
}


def lang_or_default(lang: str | None) -> str:
    return lang if lang in LANGS else "en"


def format_date(day: date, lang: str) -> str:
    lang = lang_or_default(lang)
    return f"{WEEKDAYS[lang][day.weekday()]} {day.day} {MONTHS[lang][day.month - 1]}"


def format_options(days: list[date], lang: str) -> str:
    joiner = {"en": " or ", "hinglish": " ya ", "hi": " या ", "ta": " அல்லது "}[lang_or_default(lang)]
    return joiner.join(format_date(d, lang) for d in days)


def slot_name(slot: str, lang: str) -> str:
    return SLOT_NAMES[lang_or_default(lang)][slot]


def format_slots(slots: list[str], lang: str) -> str:
    """["morning", "afternoon", "evening"] -> "morning, afternoon or evening" (in `lang`)."""
    joiner = {"en": " or ", "hinglish": " ya ", "hi": " या ", "ta": " அல்லது "}[lang_or_default(lang)]
    names = [slot_name(s, lang) for s in slots]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + joiner + names[-1]


def text(key: str, lang: str | None, **values) -> str:
    """The fixed message `key` in `lang` (English if unknown), with values filled in."""
    values.setdefault("ops_contact", settings.ops_contact)
    return TEXT[key][lang_or_default(lang)].format(**values)
