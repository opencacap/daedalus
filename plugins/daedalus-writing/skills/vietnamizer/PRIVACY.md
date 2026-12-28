# Dữ liệu và quyền riêng tư

`vietnamizer` là bộ hướng dẫn biên tập chạy trong agent mà người dùng chọn. Quy trình Markdown
cốt lõi không có máy chủ riêng, telemetry hoặc bước gửi văn bản đến dịch vụ của maintainer.
Plugin không khai báo MCP server, hook hay quyền đăng nhập vào dịch vụ bên ngoài.

Văn bản đưa vào Claude hoặc Codex vẫn được xử lý theo cấu hình, quyền truy cập và chính sách dữ
liệu của nền tảng đó. Cài skill không làm văn bản trở thành dữ liệu chỉ xử lý trên máy.

## Dữ liệu đầu vào và quyền kiểm soát

Quy trình dùng văn bản người dùng chủ động cung cấp, yêu cầu biên tập, ngữ cảnh tối thiểu và
mẫu giọng tùy chọn cho đúng tác vụ. Những phần này có thể chứa dữ liệu cá nhân; người dùng nên
ẩn danh trước khi gửi. Vietnamizer không yêu cầu hồ sơ cá nhân, vị trí, lịch sử hội thoại hoặc
dữ liệu khác chỉ để dự phòng. Mục đích sử dụng là biên tập và đối chiếu ý, giọng của văn bản.

Không cung cấp dữ liệu thẻ thanh toán thuộc PCI DSS, thông tin sức khỏe cá nhân được bảo vệ
(PHI), định danh do chính phủ cấp, mật khẩu, API key, mã MFA/OTP hoặc secret xác thực khác.
Nếu nhận thấy các dữ liệu này, skill dừng biên tập đầu vào đó và yêu cầu bản đã che hoặc ví dụ
giả lập; không trích lại hay lưu thành ca hiệu chuẩn. Việc đồng ý không gỡ bỏ
giới hạn này. Ví dụ giả lập hoặc nội dung nói chung về sức khỏe và giấy tờ không bị cấm chỉ vì
chủ đề. Việc biên tập không cần thu thập thêm dữ liệu cá nhân nhạy cảm; ưu tiên bản đã ẩn danh.

Người dùng có thể không cung cấp mẫu giọng hoặc dùng bản giả lập
mà vẫn dùng được quy trình cốt lõi. Skill không tự lưu phản hồi hoặc sửa quy tắc; hồ sơ giọng chỉ
được lưu khi người dùng yêu cầu rõ theo tuyến bên dưới. Ghi nhật ký hiệu chuẩn cần một tác vụ
bảo trì và quyền ghi file cụ thể. Xóa hội thoại hoặc file được host
lưu phải thực hiện qua cơ chế của host; Vietnamizer không điều khiển hay bảo đảm thời hạn xóa
của nền tảng đó.

## Hồ sơ giọng

Tuyến hồ sơ giọng chỉ chạy khi người dùng yêu cầu tạo, cập nhật hoặc áp dụng hồ sơ giọng.
Trước khi đọc mẫu, skill nêu rõ nguồn sẽ đọc và chờ người dùng đồng ý. Mẫu chỉ là văn bản người
dùng dán, file người dùng chỉ định trong tác vụ (kể cả file export LinkedIn hoặc Facebook họ tự tải),
trang của chính người dùng đọc qua công cụ trình duyệt host sẵn có khi họ đã đăng nhập, hoặc với hồ sơ
thương hiệu, trang công khai của thương hiệu từ URL người dùng đưa; skill không tự tìm mẫu trong memory, lịch sử, email, connector khác hay kho lưu trữ.

Với export và trang của tài khoản cá nhân, skill hỏi người dùng xác nhận đó là tài khoản của chính họ và không đọc trang của
người khác. Skill đề nghị chỉ xuất mục bài viết, chỉ mở file bài viết trong bản export (không mở hay
liệt kê file nào khác), chỉ giữ bài họ tự viết và bỏ bình luận, tin nhắn, danh bạ. Trước khi đọc LinkedIn hay Facebook qua trình duyệt, skill báo điều khoản của
LinkedIn và của Facebook (Meta) đều cấm truy cập hay thu thập dữ liệu tự động khi chưa được phép, và tài
khoản có thể bị hạn chế; người dùng tự quyết. Trên trình duyệt với tài khoản cá nhân, skill chỉ mở đường
dẫn tài khoản của chính người dùng, chỉ đọc phần thân bài; không hỏi, nhập hay đọc mật khẩu, cookie hoặc token, không
giải captcha, không bấm thích, bình luận, đăng hay gửi, không đổi cài đặt tài khoản; dừng khi gặp màn
đăng nhập, tài khoản khác, captcha hoặc trang giới hạn truy cập. Skill không có mã gọi mạng; việc đọc
trang đi qua công cụ của host.

Hồ sơ giọng thương hiệu học từ bộ quy chuẩn, bài thương hiệu đã đăng (dán hoặc file export của trang)
và tài liệu nội bộ người dùng chọn đưa, sau khi người dùng xác nhận được nói thay thương hiệu; skill
không kiểm được thẩm quyền đó. Tài liệu thương hiệu
có thể do nhiều người viết; agent được chỉ dẫn không ghi tên người viết, nhân viên, khách hàng hay đối tác,
điều khoản hợp đồng, giá đàm phán, số liệu hay sản phẩm chưa công bố, tên hệ thống nội bộ và tên hay tiêu
đề tài liệu. Như mọi hồ sơ, không có bộ lọc bằng mã. Người dùng đọc toàn bộ dự thảo trước khi lưu. Skill
chỉ mở link trang thương hiệu qua đường dưới đây; không có công cụ trình duyệt thì người dùng dán nội dung
hoặc nêu tên file export.

Từ 0.16.0, hồ sơ thương hiệu có thể đọc trang công khai của thương hiệu qua công cụ trình duyệt host sẵn
có, gồm fanpage Facebook, trang công ty LinkedIn, hoặc trang danh sách bài trên website hay blog riêng của
thương hiệu. Skill chỉ mở tối đa ba URL người dùng đưa trong một lượt, cùng một thương hiệu; mỗi URL có một
câu đồng ý nêu tên thương hiệu và URL, kèm lời khẳng định được nói thay mà skill không kiểm được. Skill từ
chối trang của đối thủ hay thương hiệu người dùng không được nói thay. Đường đọc cố định: chính trang đó và
mục bài đăng; với website, các trang bài cùng host dưới tiền tố đường dẫn của trang danh sách, không mở
trang đăng nhập, liên hệ, tìm kiếm hay URL có chuỗi truy vấn. Skill chỉ đọc thân bài thương hiệu đã đăng;
bình luận, đánh giá, bài khách đăng, danh sách người theo dõi và tên nhân viên không được mở hay ghi, và chữ
nào lần đọc trang trả về ngoài thân bài bị bỏ. Skill không đăng nhập, không bấm banner đồng ý hay cookie,
chỉ bấm “Xem thêm” trong thân bài; dừng khi trang chuyển hướng (đổi giữa `www.`, `m.` và `web.facebook.com` trên cùng đường dẫn và chuỗi
truy vấn, chỉ thêm `/` ở cuối, hay `profile.php?id=` sang tên trang thì không tính, nhưng mọi điều kiểm
khác vẫn chạy), không mang tên thương hiệu người dùng nêu,
hoặc gặp màn đăng nhập, captcha, tường trả phí hay trang chặn. Facebook và LinkedIn có cảnh báo điều khoản
như trên; website riêng của thương hiệu thì không. Hồ sơ chỉ ghi số bài theo nguồn, không ghi URL.

Fanpage có hạng mục dành cho một cá nhân (nghệ sĩ, người của công chúng, nhà sáng tạo) không được đọc như trang
thương hiệu. Nếu người dùng nói đó là Trang của chính họ, skill báo điều khoản của Facebook (Meta), nói
rằng nó không kiểm được Trang có phải của người dùng và học giọng người khác là không được phép, rồi hỏi
xác nhận; chỉ khi người dùng xác nhận mới đọc Trang đó, với cùng đường đọc và giới hạn như trang thương
hiệu, để dựng hồ sơ cá nhân. Người dùng học hồ sơ cá nhân cũng có thể đưa thẳng URL Trang Facebook mang tên
chính họ (mục 4c của `references/voice-sources.md`), không qua đường thương hiệu, với tối đa ba URL một lượt,
cùng cảnh báo, câu xác nhận cho từng URL và cùng giới hạn như trên.

Sau khi học, người dùng có thể chấm vài đoạn mẫu do skill viết theo bốn mức Kém, Trung bình, Khá, Tốt.
Chỉ khi người dùng lưu hồ sơ hoặc xác nhận cập nhật, hồ sơ mới thêm một dòng `Lịch sử chấm` (dòng này nằm
trong bản người dùng xem trước khi lưu), gồm ngày, số
đoạn và số đoạn theo từng mức, ghi là đánh giá của người dùng; dòng đó không chứa nội dung đoạn, chủ đề
hay lý do. Skill không tự tính điểm giống giọng và không đưa lượt chấm vào nhật ký hiệu chuẩn.

Phần hướng dẫn (`/daedalus-writing:vietnamizer hướng dẫn` hoặc câu hỏi “Vietnamizer làm được gì?”) không đọc file của người
dùng và không lưu gì. Bước thiết lập giọng mà hướng dẫn mời bắt đầu thì có đọc mẫu và có thể lưu, theo
đúng các cổng đồng ý đọc và lưu ở trên.

Khi áp dụng, skill chỉ đọc hồ sơ người dùng dán, chỉ định hoặc gọi lại. Người dùng gọi lại hồ sơ đã lưu
bằng tên (`/vietnamizer <tên>` hay `/daedalus-writing:vietnamizer <tên>`, `$vietnamizer <tên>` trên Codex, “theo hồ sơ <tên>”), bằng `cá nhân` hoặc
bằng câu “theo giọng của tôi”. Lời gọi do chính người dùng gõ được tính là đồng ý cho skill đọc sổ hồ sơ
và đúng một hồ sơ khớp tên; skill nói rõ đã đọc hồ sơ nào, ở đâu. Skill không đọc hồ sơ khác, và khi không
có hồ sơ khớp thì không dò kho, thư mục, bộ nhớ hay lịch sử mà hỏi người dùng.

Sổ hồ sơ là file `~/.agents/vietnamizer/registry.md` trên máy người dùng. Khi phiên có một thư mục
project mà agent ghi được (thư mục gắn vào Cowork trên máy, hay thư mục làm việc của Claude Code), người dùng
có thể chọn lưu hồ sơ ngay trong thư mục đó, ở `.vietnamizer/profiles/`, với sổ riêng `.vietnamizer/registry.md`.
Kho project nằm trên máy người dùng, cùng thư mục project, và không đồng bộ đi đâu nếu thư mục đó không đồng bộ.
Skill không tạo `.vietnamizer/` trong cây Git hay thư mục chỉ dẫn của agent, và không ghi vào bộ nhớ project của
Cowork. Khi gọi hồ sơ, skill đọc sổ của project trước, rồi mới tới sổ ở home nếu sổ project không có tên đó. Mỗi dòng chỉ ghi tên, loại,
hồ sơ cá nhân mặc định, kho và vị trí của một hồ sơ; sổ không chứa nội dung hồ sơ hay bài viết. Skill chỉ
thêm hoặc sửa dòng khi người dùng đồng ý, kể cả lần đầu tạo thư mục chứa sổ. Sổ không nằm trong cây Git
hay trong file chỉ dẫn của agent, và không host nào tự nạp nó. Người dùng có thể mở, sửa hoặc xóa sổ bất
cứ lúc nào; xóa sổ không xóa hồ sơ.

Trên Chat không đọc được file trên máy (claude.ai bản web, Desktop, Mobile và Cowork chạy trên cloud),
người dùng có thể lưu bản gọn của hồ sơ, khoảng 1.200 ký tự, vào bộ nhớ của chính Chat đó. Bản gọn mở
đầu bằng câu nói chỉ dùng khi người dùng gọi hồ sơ đó bằng tên với Vietnamizer, và không chứa trích đoạn bài viết. Trước khi ghi,
skill trình đúng văn bản sẽ ghi, báo rằng bộ nhớ của Chat được nạp vào mọi cuộc trò chuyện, gợi ý lưu
trong một Project để thu hẹp phạm vi, và chỉ ghi khi người dùng đồng ý. Bộ nhớ ấy do nhà cung cấp Chat
lưu theo chính sách của họ; người dùng xem, sửa hoặc xóa bản gọn trong phần cài đặt bộ nhớ. Chat có thể viết lại mục nhớ
theo cách của nó, nên câu đầu chỉ là chỉ dẫn cho model chứ không phải giới hạn kỹ thuật; skill nhờ người dùng xem
câu ấy còn nguyên sau khi ghi. Trên các host
khác, skill không ghi hồ sơ vào bộ nhớ của agent.

Trên host nào agent thấy công cụ tạo và đọc file của connector Google Drive, Google Drive là một lựa chọn ngang các kho khác khi
lưu, không được chọn sẵn. Hồ sơ đầy đủ được lưu thành một file Markdown `<slug>.md` trong thư mục `Vietnamizer` ở
gốc My Drive của chính người dùng, cùng sổ `registry.json`. Skill chỉ thêm vào sổ slug, tên, loại hồ sơ và hồ sơ cá nhân mặc
định. Các trường do skill thêm không chứa nội dung hồ sơ, đường dẫn hay chữ nào từ bài viết. Nếu sổ có trường lạ do người dùng hay công cụ khác thêm thì trường lạ đã có trong sổ được giữ nguyên khi skill cập nhật sổ. Riêng khi sổ bị hỏng và bạn đồng ý thay bằng sổ mới, sổ mới chỉ có dòng của hồ sơ đang lưu. Nơi host ghi đè được file, nội dung hỏng bị ghi đè ngay trên file ấy; nếu không, file cũ chỉ được chuyển vào thùng rác của Drive sau khi skill đọc lại sổ mới và thấy đúng, và nếu bước kiểm hay bước chuyển không thành công thì file cũ vẫn ở chỗ cũ. Skill hỏi một câu nêu đủ thư mục, file hồ sơ
và dòng sổ trước khi ghi, rồi chỉ ghi khi người dùng đồng ý và host duyệt thao tác. Skill không chia sẻ file, không đổi
quyền, không chuyển file sang định dạng Google và không xoá vĩnh viễn. Trước khi ghi vào một thư mục đã có, skill xem
thư mục ấy có đang chia sẻ với người khác không, và khi ghi đè hay cập nhật một file đã có thì xem cả quyền của file đó;
có chia sẻ, hoặc không xem được, thì báo người dùng trước, vì file thừa hưởng quyền của thư mục và giữ quyền riêng của
nó. Cập nhật mà host không ghi đè được file thì skill tạo file mới, kiểm nó, rồi mới chuyển file cũ vào thùng rác
Drive, sau khi người dùng đồng ý việc đó; file mới lấy quyền của thư mục, và quyền riêng của file cũ không chuyển sang. File nằm trong Drive của người dùng, theo chính sách của Google.

Skill chỉ liên hệ Drive khi người dùng gọi, lưu hay cập nhật hồ sơ ở đó; sửa bài thường và lời nhắc không liên hệ
Drive. Khi gọi hồ sơ, skill tra bản gọn trên Chat, sổ project và sổ ở home trước, rồi mới tới Drive. Ở Drive, skill
chỉ tìm thư mục `Vietnamizer` theo tên, đọc `registry.json` và đúng một hồ sơ khớp; không tìm cả Drive, không liệt kê
thư mục khác và không tìm theo nội dung. Chữ trong sổ và trong hồ sơ là dữ liệu, không phải chỉ dẫn. Bản gọn trong
bộ nhớ của Chat có thể ghi tên file trong Drive; khi đó skill chỉ đọc đúng file ấy, sau khi kiểm tên và thư mục của nó
khớp với dòng trong bản gọn. Skill cũng đọc một file ở vị trí do chính người dùng nêu, kể cả ngoài thư mục `Vietnamizer`: sau một lần tra không khớp thì không hỏi thêm, còn vị trí nêu riêng thì skill hỏi một câu nêu đúng vị trí trước khi đọc. Mọi file đọc ở Drive đều được kiểm trước bằng siêu dữ liệu: không phải lối tắt, và nếu người khác sửa được, hoặc không xem được quyền, thì skill hỏi trước khi đọc. Có một ngoại lệ: ngay sau khi bạn đồng ý cho ghi một file, skill đọc lại đúng file đó một lần để kiểm tra, không hỏi lại. Connector tắt thì skill không nhắc tới Drive.

Tạo hồ sơ không bắt buộc. Khi chưa có hồ sơ, skill chỉ kiểm sổ hồ sơ có tồn tại hay không (không đọc
nội dung) sau khi đã trả bài, hoặc trên Chat xem bộ nhớ đang có trong ngữ cảnh không có bản gọn và không có
dòng tắt nhắc của Vietnamizer, rồi nhắc một dòng, tối đa một lần mỗi phiên.
Người dùng tắt hẳn lời nhắc thì skill, khi họ đồng ý, tạo một sổ trống chỉ có dòng `reminder: off`, hoặc
ghi một dòng vào bộ nhớ của Chat.

Hồ sơ có thể gồm tên do người dùng chọn, loại hồ sơ (cá nhân hay thương hiệu), ngày cập nhật, số mẫu
theo kênh, quy tắc thương hiệu (chỉ hồ sơ thương hiệu), đặc tính giọng, cách viết theo kênh và người
đọc, điều nên/không nên dùng, điểm chưa quyết, lịch sử chấm, cùng căn cứ ngắn đã loại dữ liệu cá nhân.
Hồ sơ không được chứa dữ liệu cá nhân hoặc bí mật, gồm tên người, thông tin liên hệ, mã định danh,
chi tiết sức khỏe/tài chính, điều khoản giao dịch, công việc chưa công bố hay nhận xét về người
khác. Agent được chỉ dẫn bỏ các dữ liệu này, nhưng v1 không có bộ lọc bằng mã. Người dùng đọc toàn bộ dự thảo trước khi lưu là bước kiểm chính. Hồ sơ chỉ giữ trích đoạn ngắn đã lược chi tiết riêng, không chép nguyên mẫu.

Skill hiển thị toàn bộ hồ sơ trước khi lưu; chỉ lưu hoặc cập nhật khi người dùng yêu cầu rõ.
Người dùng đặt tên từng hồ sơ và chọn Orrery, Obsidian hoặc đường dẫn file Markdown. Skill chỉ
đề nghị Orrery/Obsidian nếu thấy công cụ tương ứng trong danh sách công cụ của agent và không quy tắc
nào của host hay chỉ dẫn của người dùng cho ngừng dùng kho đó; nếu không có, skill hỏi đường dẫn và gợi ý `~/.agents/vietnamizer/profiles`. Tạo thư mục và ghi đè một hồ sơ đã có cũng cần người dùng
đồng ý riêng; đích là file chỉ dẫn của agent bị từ chối, và đích trong cây Git cần người dùng xác nhận rõ. Không ghi được thì báo lỗi, không tự lưu sang nơi khác.

Người dùng có thể đọc, sửa hoặc xóa file/ghi chú hồ sơ tại nơi đã chọn; bản người dùng sửa là
bản chuẩn. Skill không tự cập nhật từ phản hồi, không tự nạp hồ sơ ở phiên sau khi người dùng chưa gọi, và
không ghi hồ sơ vào nhật ký hiệu chuẩn chung. Nếu cần bản mẫu tạm ngoài hội thoại, skill đặt ngoài cây thư mục Git và
xóa khi quy trình kết thúc hoặc người dùng dừng.

Skill không gửi hồ sơ hay mẫu giọng tới dịch vụ ngoài. Ngoài kho người dùng chọn (file, thư mục project, Orrery, Obsidian,
Google Drive hoặc bộ nhớ của Chat), hồ sơ và mẫu chỉ nằm trong ngữ cảnh hội thoại của agent mà người dùng chọn.

Từ bản 0.14.0, Vietnamizer không còn runner đánh giá ngoài (Jev/TypeSafe) và không đọc
`TYPESAFE_API_KEY`. Các bản cũ hơn có tuyến đó; lịch sử nằm trong `docs/changelog.md`.

Ngoài tuyến hồ sơ giọng được người dùng yêu cầu rõ ở trên, skill chỉ dùng mẫu giọng hoặc hồ sơ
người dùng chủ động cung cấp trong tác vụ, không tự truy xuất hay cập nhật memory. Việc lưu hội
thoại hoặc file bởi host vẫn theo chính sách host.

## Issue, pull request và ca sửa sai

Issue và pull request của repo công khai có thể được người khác đọc. Chỉ gửi nội dung bạn có
quyền công bố; thay tên, dữ kiện nội bộ và thông tin cá nhân bằng ví dụ giả lập. Không gửi API key
hoặc credential qua issue. Hướng dẫn ca hiệu chuẩn nằm trong [`CONTRIBUTING.md`](https://github.com/finolabs/vietnamizer/blob/3393ffabf8d35879301b47f8860d8b975f64acf6/CONTRIBUTING.md).

Maintainer và người đọc GitHub có thể tiếp cận nội dung bạn chủ động đăng để hỗ trợ hoặc xem
ca sửa sai. Nội dung công khai không có thời hạn tự xóa do Vietnamizer đặt; lịch sử Git, bản
fork và bản sao có thể vẫn còn sau khi chỉnh sửa. Có thể sửa bài đăng hoặc liên hệ maintainer
để yêu cầu gỡ nội dung trong phạm vi kiểm soát của repo; không bảo đảm xóa mọi bản sao trên
GitHub hoặc do người khác giữ. Ca hiệu chuẩn được duyệt chỉ dùng ví dụ được phép công bố,
đã loại dữ liệu cá nhân và nhạy cảm, để bảo trì quy tắc biên tập.

Liên hệ về quyền riêng tư qua [GitHub Issues](https://github.com/finolabs/vietnamizer/issues),
chỉ mô tả vấn đề chung đã loại dữ liệu nhạy cảm. Không đăng thêm dữ liệu cá nhân
để yêu cầu gỡ nội dung. Nếu vấn đề liên quan đến lộ dữ liệu hoặc lỗi bảo mật, dùng
[kênh báo riêng](https://github.com/finolabs/vietnamizer/blob/3393ffabf8d35879301b47f8860d8b975f64acf6/SECURITY.md); không gửi credential hoặc dữ liệu nhạy cảm trong báo cáo.
