# টেলিগ্রাম পোস্ট লিমিট বট

**সব জায়গায়:** `.env` ফাইলে `BOT_TOKEN` বসাতে হবে। চাইলে `REACTION` বদলান।
`bot.py`-তে `OWNER_ID = 7866585679` সেট করা আছে।
**একই টোকেনে একসাথে শুধু এক জায়গায় চালাবেন**, নাহলে Conflict (409) error আসবে।

## Termux
ZIP ফোনের Download ফোল্ডারে রেখে:

    pkg update
    pkg install python unzip nano
    termux-setup-storage
    unzip ~/storage/downloads/telegram-limit-bot.zip -d ~/bot
    cd ~/bot
    cp .env.example .env
    nano .env          # টোকেন বসান, Ctrl+O, Enter, Ctrl+X
    sh start.sh

ফোনের ব্যাটারি সেটিং থেকে Termux এর optimization বন্ধ রাখুন।

## Railway
1. GitHub এ **Private** repo বানিয়ে সব ফাইল আপলোড করুন (`.env` বাদে)।
2. Railway → New Project → Deploy from GitHub repo।
3. Variables এ `BOT_TOKEN` দিন।
4. Volume যোগ করুন (mount path `/data`), নাহলে নতুন deploy তে পোস্টের হিসাব মুছে যাবে।

## অন্য হোস্টিং প্যানেল / VPS
ফাইল আপলোড করুন, start command দিন `python bot.py`, আর `.env` বা Variables এ টোকেন দিন।
Docker: `docker build -t limitbot . && docker run -d --restart always --env-file .env -e DATA_DIR=/data -v limitbot:/data limitbot`

## GitHub
GitHub শুধু কোড রাখার জায়গা, এখানে বট ২৪ ঘণ্টা চলে না। GitHub থেকে Railway বা অন্য হোস্টিংয়ে deploy করুন।

## টেলিগ্রাম সেটিং
- বটকে চ্যানেল অ্যাডমিন করুন, Delete Messages পারমিশন দিন
- Sign Messages ও Show Authors' Profiles চালু করুন
- ওনার ও সব অ্যাডমিন বটে /start দিন
- চ্যানেলের Reactions চালু রাখুন, আর যে ইমোজি দেবেন সেটা অনুমোদিত থাকতে হবে

## নিয়ম
- অ্যাডমিন: ২৪ ঘণ্টায় ১টা পোস্ট, বেশি হলে ডিলিট (বদলাতে `bot.py` তে `ADMIN_LIMIT`)
- ওনার: যত খুশি পোস্ট, প্রতিটাতে বট রিয়াকশন দেবে

## বাটন ও চ্যানেল ম্যানেজ
- `/start`-এ Add To Channel বাটন দেখাবে; নির্ধারিত OWNER_ID (7866585679) ছাড়া অন্য কেউ ড্যাশবোর্ড বাটন দেখবে না।
- ড্যাশবোর্ডে সংরক্ষিত এবং বর্তমানে বট অ্যাডমিন থাকা সব চ্যানেল দেখাবে।
- প্রতিটি চ্যানেলের বিস্তারিত থেকে বটের অ্যাডমিন স্ট্যাটাস ও পারমিশন দেখা যাবে; নির্ধারিত ওনার চাইলে বটকে চ্যানেল থেকে সরাতে পারবেন।
- Telegram Bot API বটকে সব পুরনো চ্যানেলের তালিকা নিজে থেকে দেয় না। বট অ্যাডমিন হওয়ার পর পাওয়া পোস্ট বা membership update-এর মাধ্যমে চ্যানেল তালিকায় যুক্ত হয়।
