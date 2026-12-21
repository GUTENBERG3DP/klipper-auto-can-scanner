# klipper-auto-can-scanner

- version : 1.0rc2-20261221
- Tested env: 
  - Klipper : cf3b0475daa0d7154d2f986f94d8c184c7cf39c1
  - Moonraker : 72ed175c520e3b9e3054e9ad7d27157577300df1
  - Mainsail : 05e9e410a043fa5f2e2e461d34a35391f9982b84

## 0. 目的と原理

### 0.1 目的

- CANバスを使用するKlipperシステムで、ツールヘッドのCANボードを入れ替える際に、新しいツールヘッドボードのCAN UUIDを自動認識させるためのプログラムです。

### 0.2 原理

- 本プログラムは、systemdのサービスとして登録されます。デバイスを起動する際に一度だけ自動実行します。また、<code>mainsail/fluidd UIの「system/service」</code>から強制実行こともできます。
- 本プログラムはCAN UUIDスキャンを実行し、そのUUIDを<code>deviceConfigName</code>で指定された設定項目名の<code>canbus_uuid</code>に代入します。
- ※<code>2つ以上</code>のUUIDがスキャンされる場合、どれを使用するか特定できないため、本プログラムは異常状態で終了します。

### 0.3 printer.cfg を書き換える条件

書き換えるのは、次のすべてを満たすときだけです。

- CANスキャンが正常に終わった（<code>can0</code>がない等でスキャンが失敗したときは、異常状態で終了します）
- 設定にないUUIDが、ちょうど1つ見つかった
- 設定中のツールヘッドのUUIDが、CANバス上に見えていない

最後の条件は、メインMCUの基板を交換した場合のためです。このとき Klipper は古いメインMCUに接続できず、ツールヘッドにもIDを割り当てません。そのため、新しいメインMCUと古いツールヘッドが両方見えます。以前の版は、新しいメインMCUのUUIDをツールヘッドの設定に書き込んでいました。この場合は書き換えずに異常状態で終了するので、<code>[mcu]</code>の<code>canbus_uuid</code>を手で直してください。

書き換えるときは、次のように動きます。

- 変えるのは<code>deviceConfigName</code>の<code>canbus_uuid</code>の行の値だけです。コメント、書式、SAVE_CONFIG の部分など、ほかの行はそのまま残ります。
- 書き換えたあとの内容を Klipper と同じ規則で読み直し、変わったのがその値だけであることを確かめてから保存します。
- 一時ファイルに書いてディスクへ確実に書き出し、それを printer.cfg に置き換えます。書き込み中に電源が切れても、printer.cfg が途中で切れた状態にはなりません。所有者と権限は元のまま保ちます。

## 1. インストール
<pre>
cd ~
git clone https://github.com/ChipCE/klipper-auto-can-scanner
cd klipper-auto-can-scanner
chmod +x ./install.sh
./install.sh
</pre>

## 2. 設定ファイル
<code>config.json</code>
<pre>
{
  "scannerPath" : "./scan.sh",
  "scanTimeout" : 10,
  "deviceConfigName": "mcu toolhead",
  "mainMcuUsingCan" : true,
  "klipperConfigFile": "/home/pi/klipper_config/printer.cfg",
  "backupKlipperConfig" : true,
  "restartKlipper": true,
  "blackList": [],
  "whiteList": []
}
</pre>

- <code>scannerPath</code> : CANスキャンコマンドを呼び出すスクリプトファイル。基本は変更不要。(例:"./scan.sh")
- <code>scanTimeout</code> : CANスキャンの最大時間。(単位:秒)、(例:3)
- <code>deviceConfigName</code> : printer.cfgに指定されたツールヘッドの設定項目名。(例:mcu toolhead)
- <code>mainMcuUsingCan</code> : メインmcuがCAN通信で接続する場合trueにセットする。(例:true/false)
- <code>klipperConfigFile</code> : printer.cfgのパス。(例:"/home/pi/klipper_config/printer.cfg")
- <code>backupKlipperConfig</code> : 設定を書き込む前に、現在の設定のバックアップをするかどうか。バックアップファイルは<code>klipperConfigFile</code>で指定された設定ファイルと同じフォルダーに配置されます。ファイル名<code>klipper-auto-can-scanner_backup-yyyymmdd-hhmm_printer.cfg</code>。(例:true/false)
- <code>restartKlipper</code> : 設定を変更した後、klipperを再起動させるかどうか。(例:true/false)
- <code>blackList</code> : ブラックリスト。ここに記載されたUUIDをスキップする。(例:["uuid1","uuid2"])
- <code>whiteList</code> : ホワイトリスト。ここに記載されたUUIDのみ使用する。記載しない場合は全て使用可。(例:["uuid1","uuid2"])
- ※Klipperのインストール場所が変更された場合、または<code>can0</code>以外のインターフェースを使用する場合等は、<code>scan.sh</code>内のスキャンコマンドを修正する必要があります。

## 3. ログファイル

ログファイル : <code>~/klipper-auto-can-scanner/klipper-auto-can-scanner.log</code>

## 4. 注意

- printer.cfg は Klipper と同じ規則で読みます。同じ項目が2回書かれていても止まりません（後に書いたほうが使われます）。行末の<code>#</code>や<code>;</code>以降はコメントとして扱います。
- 1.0rc1 までは書き換えのたびに行頭のコメントが消えていましたが、今の版ではコメントも書式も残ります。
- <code>[mcu]</code>と<code>deviceConfigName</code>の<code>canbus_uuid</code>は、printer.cfg の中に、行頭から（字下げせずに）書いてください。include したファイルに書かれている場合は、書き換えずに異常状態で終了します。

## 5. テスト

<pre>
python3 -m unittest discover -s tests -v
</pre>

仮の<code>scan.sh</code>と printer.cfg を一時フォルダに作り、本プログラムをサービスと同じ形で実行して、書き換える場合と書き換えない場合を確かめます。CAN機器やKlipperは要りません。

## 6. ライセンス
本プログラムは、[Klipper](https://github.com/Klipper3d/klipper)（GPL-3.0ライセンス）のコードを使用しているため、同じライセンス体制でコードの公開が義務付けられます。詳細については[ライセンスを確認](./LICENSE)してください。