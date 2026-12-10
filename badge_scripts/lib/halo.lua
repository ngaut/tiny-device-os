-- A reusable 28px glow on the round display (d.halo, loaded on its first call). The returned
-- painter only draws: compose it with app content, then present the complete frame once. The
-- source mask is shared by instances (one quadrant; the firmware mirrors it for the left half);
-- colour palettes belong to each.
-- BEGIN GENERATED HALO MASK
local function halo_mask()
  return {
    {150,[[cddefhikmooqqrqrqpnmkjhgedcc]]},
    {150,[[ccdeghjkmnpqrrrqqpomljhffddc]]},
    {150,[[cddefhilmopqqrrrppnmkjhgedcc]]},
    {150,[[QceeUhjk\npqbrrrapomZihfSddc]]},
    {150,[[cddefhikmooqqrqrppnmkjgfedcc]]},
    {150,[[cceeghjknopqrrrqqpomlihffddc]]},
    {150,[[cddffhjlmopqqrrrppnmkjhgedcc]]},
    {150,[[QceeUhjl^opqbrrqaoomYihfSddc]]},
    {150,[[cddfgijlmopqqrqqppnmkigfedcc]]},
    {150,[[ddSeghXlno`qrrbqqo^lkiVfedRc]]},
    {150,[[cddfgijlmopqqrrrponmjigfddcc]]},
    {150,[[RdSfUiYl^oaqbrbqao^lYiVfSdRc]]},
    {149,[[ccddfgijlmopqqrqqpomljigfddcc]]},
    {149,[[cRdSfViYlnoaqrrbqqo^lkiUfedQ]]},
    {149,[[ccdefgikmnoprqrqqpomljigfddc]]},
    {149,[[cRdSfViYm^oaqbrbq`o^lYhUfScR]]},
    {149,[[ccdefgjkmnpprrrqqpomljifeddc]]},
    {149,[[cRdSfVjZm_paqbrbq`o\kXhUeScQ]]},
    {149,[[ccdeghjkmnpqrrrqqoomlihfeddc]]},
    {149,[[cRdTgWjZm_parbrbq`n\kXhUeRcR]]},
    {149,[[ccSeghXkno`qrrbqqo^lkiVfedQc]]},
    {148,[[QcReTgWjZm`parbrbp`n\kWgTeRcQ]]},
    {148,[[cQcefVikl^oqqbrrqaonlkhgfeccc]]},
    {148,[[QcReUhXk\n`pbrbrbp_mZjWgTeRc]]},
    {148,[[cQdSfhiYlnoaqrrbqpn\kjhUedcQ]]},
    {148,[[QcSeUhXk\n`qbrbqap_mZjWgTdRc]]},
    {148,[[cRdfgWjlm_pqqbrrp`nmkXhgeRcc]]},
    {147,[[cRdSfViYl^oaqbrbqao^lYiVfSdRc]]},
    {147,[[QcRdTgWjZm_paqbqap_nZjWgTdRcQ]]},
    {147,[[cRdSfViYm^oaqbrbqao^lYiVfSdRc]]},
    {147,[[QcReUhXk\n`pbrbqap_mljWgfdRc]]},
    {147,[[QRdTgWjZm_paqbrbq`o\kXhUeScQ]]},
    {146,[[cQcSeUhXl^n`qbrbqao^lYiVfSdQc]]},
    {146,[[QcReTgWj\n`pbrbrbp`n\kWgUeRcQ]]},
    {146,[[cRdSfViYl^oaqbrbq`o^lYiVeSdQc]]},
    {146,[[QQSeUVXk\^`qbbbra`_mZXWgTdRc]]},
    {145,[[QcRdTgWjZm_paqbqbp`n\kXhUeRcQ]]},
    {145,[[QRdSTViYZ^oaabrbqao^lYiVfTdRc]]},
    {145,[[QcReUgWk\n`pbqbrap_n\jWgTdRcQ]]},
    {145,[[QRRTUWXZm_`aqbbbq`_^lYWVfSRRc]]},
    {144,[[cQcSeUhXk\n`qbrbqao_mZjVfTdRc]]},
    {144,[[QQReTUWk\^`pabbrb``n\YXhUSScQ]]},
    {144,[[cRdSfViYl^oaqbrbqao^lYiVfSdQc]]},
    {144,[[RRSSUVXY^_`abbbba`_\ZjWUTeRQQ]]},
    {143,[[QcRdTgWjZm_paqbrbp`n\kXhUeRcQ]]},
    {143,[[QRRSTVWYZ^_aabbbqa__mYWVfSRRc]]},
    {143,[[QcSeUhXk\n`pbrbqap_mZjWgTeRcQ]]},
    {142,[[QQRSTUWXZ\_`aabbba`_^ZYWUTSRRQ]]},
    {142,[[QRdSTViYZ^o`qbrbqao^mYiVfSdRc]]},
    {142,[[RRSSUVXY\^``bbbbb``^\YWUUSRQQ]]},
    {141,[[QcRRTgWjZm_paqbrbq`o^kXhUeSdQc]]},
    {141,[[QRRTTVWYZ^_aabbbaa`_\ZXWUTRRQ]]},
    {141,[[QQSeUVXk\^`pabbqa`_mZYWgTeRcQ]]},
    {140,[[QQRSTUWXZ\_`aabbba`_^ZYWVTSRRQ]]},
    {140,[[QRdSTViYZ^o`abrbaao_mZiVgTdRc]]},
    {139,[[QRRSSUVXY\^`abbbbb``^\YXVUSRQR]]},
    {139,[[QQRSTUWXZ\_`aqbbbp`^^kXVUeSRQc]]},
    {139,[[QRRTUVWZ\^_aabbbaa__\ZXWUTRRQ]]},
    {138,[[QQRSSUVXk\^`pbbbqa`_mZYWgTSRcQ]]},
    {138,[[AQSSUVXY\^``abbbba`_^ZYWVTSRRQ]]},
    {137,[[QQRRTUWWY\__aabbbaa_^ZYWVTTdRQ]]},
    {137,[[QRRSTVWYZ^_`abbbaa`_\\XWUUSRQQ]]},
    {136,[[QQQSSUVXY\^``babbb``^\kXVUeSQQc]]},
    {136,[[RQBSUUGXZ\M`abbbbaa_^ZYWVTTRRQ]]},
    {135,[[QQRRTTVWYZ^_aabbbaa`_\ZXWUTRRQQ]]},
    {135,[[QBRSTFVYZ\^`abbbbb``^\YXVUSSRQQ]]},
    {134,[[QQQSSUVXY\^_`aabbba`^^ZYWVTSRRQ]]},
    {134,[[AQBSDUWXJ\_`OabbPaa`M\ZXWUTSRQQ]]},
    {133,[[QQRRSTVWYZ^_`ababaa`_\ZXWUUSRQQ]]},
    {133,[[QRRCTVVHY\^N`bbPbba`^^ZXVVTSRRQ]]},
    {132,[[QQQRSUUWY\\_`aabbba`_^ZYWVTSRRQ]]},
    {132,[[BQBSDUGXJ\M_OaPbbaO`_\JXWUDSRQA]]},
    {131,[[AQRRTTVWYZ^_`abbbaa`_^\YXVUSSQQQ]]},
    {131,[[QBRCTFVIZK^`aPbbbPa`_LZYWFTSRRQ]]},
    {130,[[QQQSSUVXY\^_`aabbbaa_^ZYWVTTRRQQ]]},
    {130,[[AQCSDUGXJ\M`OaPbPaO`M\JXGUUSBQR]]},
    {129,[[QQBRTUFWYZ^_`ababaa`_^\YXVUSSQQQ]]},
    {128,[[AQBRCTFWIZL_N`PbPbPaN^^ZIWVTCRRQ]]},
    {128,[[QBRSTEVXY\^_`aabbba`_^ZYWVTTRRQQ]]},
    {127,[[QBRCSEVHYK\M`OaPbPaO`M\JXGUDSCQA]]},
    {127,[[AQBSDUWXJZ^_OabbPaa`_\\YXVUSSQQQ]]},
    {126,[[AQBRDUFWIZL_NaPbPbP`N^KZIWFTCRBQ]]},
    {125,[[AQRRCTVWIY\^N`abPbba`_^ZYWVTTRRQQ]]},
    {125,[[QBRCTEVHYK^N`OaPbPaO_M\JXGUDSBQB]]},
    {124,[[QAQCSEVGXJ\M_aaPbbaO__\JXWVESRQQQ]]},
    {123,[[QAQCSEUGXJ\M_OaPbPaP`N^KYHVFTCRBQ]]},
    {123,[[AQBRDUGWIZL_`aPabbP``^LZYWVTSRRQQ]]},
    {122,[[AABSDEFWIZL_NaPbPbPaN_LZIXGUDSBQA]]},
    {121,[[AQBRCTFVHYK^M`OaPbPaO_M\ZXGUTSBQQ]]},
    {120,[[AABRCTFVHYK^M`OaPbPaO`M\JYHVESCRBQ]]},
    {120,[[QBRCSEVHYJ\M_OaPbPaa`M^\YHVUTCRRQ]]},
    {119,[[ABRCCEVGHJ\MMOaPbPbP`N^LZIWFTDRBQA]]},
    {118,[[QAQBSDUGXJZL_N`PbPaO`N^LZIWFUDRBQA]]},
    {117,[[ABQBCDUGGIZL_NaPbPbPaO_L\JXGUESBQB]]},
    {116,[[QAQBRDTFWIZK^N`OaPbPaO_M\JXGUESSQAQ]]},
    {116,[[BABBDEFGIJKLN`OOPbPOO`M^KYHVETCRBQ]]},
    {115,[[AQBRCTFVHYK^M`OaPbPaO`M^KYHVFTCRBQA]]},
    {114,[[AABBDDFFHYKKM`OOPbPOP`N^LZIWFTDRBQA]]},
    {113,[[AQBRCTEVHXJ\M_OaPbPaP`N^LZIWFTDRBQA]]},
    {112,[[AABBCDEFHIJKMMOOPPPPPaNML\JHGUDCCRAQ]]},
    {111,[[AQBBCSEEGXJ\L_NaPaPbPaN_LZJXGUDSCQAQ]]},
    {110,[[AABBCCEEGHJJLMNOPbPPPaOMM\JHHVESCRBQ]]},
    {110,[[QABCSDUGXIZL^N`PaPbPaO_M\JYHVETCRBQA]]},
    {109,[[ABBCCEEGHIJLMNNPPPPPOONMLKIHWFDDRBAA]]},
    {108,[[AAACSDEGWIJL^NNOaPbPaO`M^KYHWFTDRBQA]]},
    {107,[[ABBCCDEGGIJLLNNOOPPPOONNLKJIWFEDSBAA]]},
    {106,[[AAACSDEFWIJK^M`OaPbPaO`N^LZIWFUDSBQAQ]]},
    {105,[[ABBCCDEGGIJKLNNOOPPPPPNNMLJJHGEECCBBQ]]},
    {104,[[AAACCDEFGIIKLMNOaPPPaONN^LZJXGUESCQAQ]]},
    {103,[[ABBCCDEGGIIKLMNOOPPPPPONMLKJHGFECCBBQ]]},
    {101,[[AAABCCDEFGIIK^MNOaPPPaPON_L\JXGVESCRBQA]]},
    {100,[[AA2BCC4EGGIIKLMNOOPPPPPOOMMKJIHFEDCBBAA]]},
    {99,[[AAABCCDEFGIIKKMMOOPPPOPON_LKJXHFETCRBQA]]},
    {98,[[AA2BCC4EGGIIKLMNOOPPPPPOOMMKKIHFFDDBBAA]]},
    {97,[[AABBCCDEGGIIKLMNOOPPPaPOO_MKKYHFFTCRBQA]]},
    {96,[[2A2B3C5EGH9JKL=NOOPPPPPOONMKKIHGFDDBBAA]]},
    {94,[[AAABBCCEEGGIJKLMNOOPPPOPOOMMKKIHGFTDBBQAA]]},
    {93,[[A2A2B3D5EGH9JLL=NOOPPPPPOONMLKIHGFEDCBAAA]]},
    {92,[[AAABBCDEFGHIJKLMNOOPPPOPOOMMKKYHGFTDCBQAA]]},
    {91,[[A2B2B4D5F8H:J<L>NOO@PPP@OONMLKIIGFEDCCBBA]]},
    {89,[[AA1ABB4DEFGHIJLLMNOOPPPOPOOMMKKIHGFDDCBAAA]]},
    {88,[[1A2B3C4D6F8H:JLM>NOO@PPP@OONMLKIIGFEDCCBBA]]},
    {87,[[AA2BCCDDFFHHJKLLNNOOPPPOPOOMMKKIHGFDDCBQAA]]},
    {85,[[A1A2B3C5E6G9I:K=M>N@P@P@P@OOM=KKI9GFEDCCBBA]]},
    {84,[[A1A2B3C5EFG9IJK<MNNOOPPPOOONMMKKIHGFDDCBAAA]]},
    {82,[[1A2A2C4D5F7G9J;K=M>O@P@PPP@OOM=KKI8GFEDCCBBA]]},
    {81,[[1A2B3BDD5FGH9JKLMMNOPOPPPOONNMLKJIHGFDDCBAAA]]},
    {79,[[12A2B3C4E6F8H:J<L>N?O@P@P@P@N>M=K;I8GFE4CCB2A]]},
    {77,[[1A1A2B3C4E6F8H:JLL=NOO@OPPPOONNLLKJHHFFDDCBAAA]]},
    {76,[[112B2B4D5E7G9I;K<M>N?O@P@P@O?N>M<KJI8FFD4CCBBA]]},
    {74,[[A1A2B3C4D5F7G9I;KLM>NOO@PPPPOONNLLJJHHFFDDBBAAA]]},
    {72,[[11212B335E668H:J;L=M?O@O@P@P@O?N>L<J:H8F6D4BBA2A]]},
    {70,[[A1A1A2B3C5E6G8H:J<L=M?N?O@PPO@ONM=LKJIHGFEDCBBAAA]]},
    {68,[[1121223C445F779I:K<M>N?O@P@P@O@O?M=L;J9H7F5D3BBA1A]]},
    {66,[[A1A2A2B3C4E6F7H9I;K=M>N?O@P@PPO?NNM=KKIIGGEECCBBAAA]]},
    {64,[[1121223344557789:J<<=M>?@O@P@P@O?N>M=K;I9G7E5D3B2A1]]},
    {62,[[11A112B334D5F7G8I:J<L=M>O@O@P@O@O?N>L<JJI8GFE4CCBBAA]]},
    {60,[[11212233445566889:;K==>N?O@P@P@P@O?N=L<K:H8G6E4C3B2A1]]},
    {58,[[1112A223C4D5E7G8I:J<L=M>N?O@O@P@O?O>MML;JIH8FEDDCBBBAA]]},
    {55,[[121212233445567889:;;<=>>?O@?@P@@@O?N>M=L;J9H7F5D4C2B2A1]]},
    {53,[[11112222334D567G88:J;K=M>N?O@O@P@O@O?N>L<K;I9G7E5D3BBA1A]]},
    {50,[[11!12222334455668899;;<<=>>>@O@@@P@?@O?N>L<K:I8G7E5C3B2A2A]]},
    {47,[[111121223343456F778I::;K<M>N?O@O@P@P@O?N>M=L;J:H8F6DDC3BBA1A]]},
    {44,[[!1!1"2"233$355667788::;;<<==????@@@@@@@??N>==L;:9H7F6D4C3B2A2]]},
    {40,[[11111112222334455667799::;<=M>>?O??@O@P@O?O?M=L<K:I9G7E5D3B2A1A1]]},
    {36,[[!1!1!1"2"233#344%5667799::;;<<>>>>??@@@@@@@??>>M=<<J:98G6E5D3B2A2A1]]},
    {32,[[1!111!121223233445566778899:;<<==>N??@O@P@P@O@O?N>M<K;J9H8F6E4C3B2A1A]]},
    {27,[[1!1!1"1"1"2"2#3$3$4%5&6'788)9;;,<==>>????@@@@@@@?@??>><<;;9987F644C322A1A]]},
    {21,[[!1!1!1!1!1"1"2"233$3445566778899::;;<<==>>????@O@@@O???N>M=K;J:H8G6E5D3B2A2A1]]},
    {12,[[!!!!!!!1!!"1"1"2"2#2#3$3$4%5%5&6'7(8)9::+;<<==>>??@?@@@@@@@????>><<;;:9H866E433B2A2A1]]},
    {0,[[!!1!!!1!!!1!1!1!1"1"1"1"2#2#3#3$4$455&566778899::;;<<==>>?>??@?@@@P@?@O?>>M=L<J:I8G7F5D4C3B2A1A]]},
    {0,[["!"!"!"!""""""""#"#"#3##$3$$%4%5&5&6'7(8)9)9*:+;,<-=>>/???0@@@@@@@@?@??>>=<;;:98876554433B212]]},
    {0,[[""""""""2""#2#2#3#3$3$4$4%5%5&6'6'7(899*9::+;<<==>>>>??@?@@@@@@@????>>==L;::I877F5D4C3B2A1A1]]},
    {0,[[##$#$#$#$#$$$$$$%$%5%%&6&6'7'7(8)8)9*:+;,<-<-=.>/>??0?@@0@@@@?@??>>==<<;;::887755443322A11]]},
    {0,[[$%4%$%4%%%5%5&5&6&6&6'7'7(8(8)9*:+:;;,<====>>?>??@?@@@@@@@?@??>>>>L<;;J:99G7F6D4C3B2A2A1]]},
    {0,[[&&&&'&'&'&''''''(((()8))*9**+;+;,<-<-=.>.>/?0?0?0@0@0@0@@?/??>>==<<;;:98876554433221211]]},
    {0,[['('('(((8(()8)8)9)9*9*:+:+;,;,<-<-=.>>>/???0?@@@@@@@?@??>?>>==<<;;::8877F544C322A1A1A]]},
    {0,[[*)*)*)********++++,;,+,<-<-=.=.>.>/?/?0?0@0@0@0@0@@?0??>.=>=<;;::998866554433221211]]},
    {0,[[++;+++;++,;,;,<,<-<-=-=.=.>.>/>/?/?@?0?@@0@@@@?@????>>====;;::99887655D433B212A1A]]},
    {0,[[-,-,--------.-.-..../././?//0?0?0@0@0@0@0@0@0?/?/>.>.=-<<;+::9(7766554433221211]]},
    {0,[[-.-.-...>...>.>/>/?/?/?0?0?0?0@0@0@0?0?0???/>?>>==<=;<;;99887766554433221111A]]},
    {0,[[//////////0/0/0/0/0@000@000@0@0@0@0@0?0?/>/>.=.=-<,;+::9)887655443332221111]]},
    {0,[[/0?0/0?0/0?0@0?0@0@0@0@0@0@0@0?0?0???/>>>.==<<;;;;99997766554433332212A11]]},
    {0,[[0000000000000000000000000@0/0?/?/>/>.=.=-<,;,;+:*9)8(7'665%443#2222121]]},
    {0,[[/000/000?000?0?0?0?0?/?/?/>/>.>.=-=-<,;,;;:*998(77665545343322121111]]},
    {0,[[0/0/0/0/0/0/0/0////?/./>...=.=-<-<,;+:+:*9)8(7'6&5&5%443#232"12111]]},
    {0,[[//>///>/./>/>/>.>.=.=.=-<-<,<,;+:+::9)888(776655443433222211111]]},
    {0,[[.......-.-.-.------,-,,+,;+*+:*9*9)8(7'7'6&5%4$4$3#2#2"1"1!1]]},
    {0,[[,-,-,,,,<,,,;,+,;+;+:*:*9*9)8(8(7'6'6&5%444$333#221211111]]},
    {0,[[+++++++++*+*+****)*9)))8(((7'7'6&5&5%4$4$3#3#2"2"1"1!1]]},
    {0,[[)*9)))9)))8)8)8(8(7(7'6'6&6&5%5%4$3$3#232"221211111]]},
    {0,[[((('('('(''''''&'&&&&%&%%5%$$4$#$3#2#2"2"1"1"1!1]]},
    {0,[[&&&&%&%&5&%&5%%%4%4%4$4$3#3#2#2"2"1"1!1!111!]]},
    {0,[[%$%$%$%$$$$$$$$#$#$3###2#"#2"2"1"1"1!1!1]]},
    {0,[[##3###3###2#2#2#2"2"2"1"1"1!1!1!1!1]]},
    {0,[[#"""#""""""""""!"!"!"!"!"1!!!1]]},
    {0,[[!!!"!!!!1!!!1!!!1!1!1!1]]},
    {0,[[!!!!!!!!!!!!!]]},
  }
end
-- END GENERATED HALO MASK

local halo_rows,halo_keys
return function(options)
  assert(gfx.indexed,'halo needs indexed-pixel firmware')
  options=options or {}
  local period=options.period or 10000
  local floor=options.floor or 0.30         -- the dimmest the glow gets, 0..0.95
  assert(type(period)=='number' and period>=4000 and period<math.huge,
    'halo period must be finite and at least 4000ms')
  local stops=options.colors or {0xa399f5,0xf396c1,0xfabb90,0x7cdcbe,0x64cbed}
  local function validate(colors)
    assert(type(colors)=='table' and #colors>=2 and #colors<=8,'halo needs 2 to 8 colours')
    for _,color in ipairs(colors) do
      assert(type(color)=='number' and color>=0 and color<=0xffffff and color%1==0,
        'halo colours must be RGB integers')
    end
  end
  validate(stops)
  if not halo_rows then
    halo_rows=halo_mask()
    halo_keys={}
    for c=33,126 do
      if c~=91 and c~=93 and #halo_keys<80 then halo_keys[#halo_keys+1]=c+1 end
    end
  end
  local tones,palettes,packed={},{},{}
  for q=1,4 do
    palettes[q]={}
    for i=1,128 do palettes[q][i]='\0\0' end
  end
  local function recolor(colors)
    local slot=1
    for q=1,4 do
      for hue=0,4 do
        local index=q==1 and hue or q==2 and 8-hue or q==3 and 8+hue or 16-hue
        local at=(index%16)/16*#colors
        local n=math.floor(at)
        local f=at-n
        f=f*f*(3-2*f)
        local a,b=colors[n+1],colors[(n+1)%#colors+1]
        local r=((a>>16)&255)*(1-f)+((b>>16)&255)*f
        local g=((a>>8)&255)*(1-f)+((b>>8)&255)*f
        local blue=(a&255)*(1-f)+(b&255)*f
        for shade=0,15 do
          tones[slot]=r*shade/15
          tones[slot+1]=g*shade/15
          tones[slot+2]=blue*shade/15
          slot=slot+3
        end
      end
    end
  end
  recolor(stops)
  local current=stops
  local last,start,cached
  local falloff={}
  return function(t,colors)
    t=t or now()
    colors=colors or stops
    if colors~=current then
      validate(colors)
      recolor(colors)
      current=colors
      cached=nil
    end
    if not last or t-last>1000 then start=t end
    last=t
    -- Start visible immediately, then exhale and inhale over the full period.
    -- Inhale: brighten and spread the soft falloff. Exhale: dim and draw it in.
    -- Geometry stays fixed; reshaping the palette avoids moving or jagged edges.
    local level=math.floor((1+math.cos((t-start)*2*math.pi/period))*64+.5)
    if level~=cached then
      local breath,at=level/128,1
      for shade=0,15 do
        falloff[shade+1]=(floor+(0.95-floor)*breath)*(shade/15)^(1.6*(1-breath))
      end
      local floor,pack=math.floor,string.pack
      for q=1,4 do
        local palette=palettes[q]
        for k=1,80 do
          local gain=falloff[(k-1)%16+1]
          palette[halo_keys[k]]=pack('<I2',(floor(tones[at]*gain/8)<<11)|
            (floor(tones[at+1]*gain/4)<<5)|floor(tones[at+2]*gain/8))
          at=at+3
        end
        packed[q]=table.concat(palette)
      end
      cached=level
    end
    local pixels,canvas=gfx.indexed,gfx.canvas()
    gfx.canvas(360)
    for i,row in ipairs(halo_rows) do
      local x,w=row[1],#row[2]
      pixels(180+x,180-i,w,1,row[2],packed[1])
      pixels(180+x,179+i,w,1,row[2],packed[2])
      pixels(180-x-w,179+i,w,1,row[2],packed[3],true)
      pixels(180-x-w,180-i,w,1,row[2],packed[4],true)
    end
    gfx.canvas(canvas)
  end
end
