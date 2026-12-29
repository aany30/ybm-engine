# ManyChat ko agent se jodna

Yeh steps tab karna jab server online ho. ManyChat mein kuch buttons ke naam thode alag ho sakte hain.

## Pehle
1. Instagram ko **Professional account** banao (Creator ya Business).
2. Instagram mein **Settings > Messages and story replies > Message controls > Connected tools** on karo.
3. ManyChat mein account banao, Instagram connect karo, aur Pro (ya uska trial) shuru karo.

## Key save karna
1. ManyChat mein **Settings > API** se key banao.
2. `ybm-engine` folder mein `uv run connect.py` chalao aur key wahin paste karo. **Key chat mein mat bhejna.**
3. `uv run server.py` chalao.

## ManyChat mein automation
1. **Default Reply** kholo (Instagram). Ise **har message pe** chalne wala rakho, "24 ghante mein ek baar" nahi.
2. Usme ek hi step rakho: **Action > External Request**.
   - Method: `POST`
   - URL: `https://<server ka address>/manychat`
   - Header: naam `X-YBM-Secret`, value `.env` ka `MANYCHAT_SECRET`
   - Body: **Full Contact Data**
3. **Test the request** dabao. `"status": "received"` aana chahiye.
   Test bhi ek asli message mana jayega, isliye agent us contact ko jawab bhej sakta hai.
4. Is flow mein koi message mat jodna. Jawab hamara server khud bhejta hai.
5. ManyChat ka apna AI aur purane keyword automations band rakho, warna lead ko do jawab milenge.

## Owner khud jawab dena chahe
ManyChat hume nahi batata ki owner ne Instagram app se reply kiya. Isliye pehle agent ko chup karo:

    uv run inbox.py --take @username

Ya seedha yahin se jawab bhejo:

    uv run inbox.py --reply @username "Message"

Agent ko wapas dena ho:

    uv run inbox.py --give-back @username

## Asli account pe check karna
- [ ] Do message jaldi-jaldi bhejo: dono pahunche ya sirf doosra?
- [ ] Sirf photo bhejo: ManyChat hume batata hai ya nahi?
- [ ] Hindi mein lamba message theek dikhta hai?
- [ ] Owner Live Chat se reply kare toh ManyChat automation kitni der rukta hai?
